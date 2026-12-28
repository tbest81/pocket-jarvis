"""Jarvis checks himself every 5 minutes and tells him on WhatsApp when something is wrong, once, and again
when it is fixed. Silent while everything works. "health?" gives the full report at any time.

Checked: background jobs still running, live prices updating, BingX account readable, Gemini answering,
rejected requests (a bug in our set-up), disk, memory and a pending reboot. In the evening, if tools crashed
during the day, one short summary. (If the WhatsApp bridge itself is down nothing can reach him; systemd
restarts it, and the problem shows up in "health?" afterwards.)"""
import collections
import datetime
import os
import re
import shutil
import threading
import time

from .. import config, events
from ..log import log

EVERY = 300                    # seconds between checks
REPEAT = 6 * 3600              # a problem that stays is mentioned again after this long
DIGEST_AT = (21, 30)           # evening summary of tool errors (only if there were any)
JOBS = ("market", "bingx", "reminders", "school", "mail", "usage", "briefing", "telegram", "autotrade")
_started = time.time()
_expected_jobs = set()


def _meminfo():
    d = {}
    with open("/proc/meminfo") as f:
        for line in f:
            k, v = line.split(":", 1)
            d[k] = int(v.split()[0])
    return d


def server_status() -> str:
    """The server's disk usage, free memory and uptime. Use only when he asks how the server is doing."""
    try:
        du = shutil.disk_usage("/")
        mi = _meminfo()
        with open("/proc/uptime") as f:
            up = float(f.read().split()[0])
        reboot = " A reboot is needed after updates." if os.path.exists("/var/run/reboot-required") else ""
        return "Disk %.0f%% used (%.1f GB free). Memory available %d MB of %d MB. Uptime %.1f days.%s" % (
            du.used / du.total * 100, du.free / 1e9, mi.get("MemAvailable", 0) / 1024, mi.get("MemTotal", 0) / 1024,
            up / 86400.0, reboot)
    except Exception as e:
        return "STATUS FAILED: " + str(e)[:120]


# ---------------------------------------------------------------- the checks: key -> problem text, or nothing
def _check_jobs():
    alive = {t.name for t in threading.enumerate() if t.is_alive()}
    if not _expected_jobs:
        _expected_jobs.update(j for j in JOBS if j in alive)      # what was running at the first check
    dead = sorted(_expected_jobs - alive)
    if dead:
        return {"jobs": "background job(s) stopped: %s. Restart me: systemctl restart jarvis" % ", ".join(dead)}
    return {}


def _check_prices():
    from . import market
    age = time.time() - market._board.get("crypto_t", 0.0)
    if time.time() - _started > 180 and age > 180:
        return {"prices": "live prices have not updated for %d min (BingX not reachable?)" % (age // 60)}
    return {}


def _check_bingx():
    from . import bingx
    if bingx._creds()[0] and bingx.status() is None:
        return {"bingx": "I cannot read your BingX account (key, permission or BingX itself)"}
    return {}


def _check_telegram():
    """Copying depends on it: with a dead reader no new trade and no close of the traders would be seen."""
    from . import telegram_watch
    if not telegram_watch._login():
        return {}
    age = time.time() - max(telegram_watch._info["seen"], _started)
    if age > 600:
        return {"telegram": "I have not been able to read the traders' Telegram for %d min (%s), so I miss their new trades and closes" % (
            age // 60, telegram_watch._info["state"])}
    return {}


def _check_model():
    fails = events.since(1800, "model")
    if len(fails) >= 3 and fails[-1][0] > events.last_ok("model"):
        return {"model": "Gemini has not answered %d times in the last 30 min (Google busy or quota used up)"
                % len(fails)}
    return {}


def _check_bugs():
    bugs = events.since(EVERY * 2, "bug")
    if bugs:
        return {"bug": "something in my set-up is broken: " + bugs[-1][2]}
    return {}


def _check_server():
    out = {}
    du = shutil.disk_usage("/")
    if du.used / du.total > 0.85:
        out["disk"] = "the server disk is %.0f%% full" % (du.used / du.total * 100)
    avail = _meminfo().get("MemAvailable", 0) / 1024
    if avail < 250:
        out["memory"] = "only %d MB of server memory is free" % avail
    if os.path.exists("/var/run/reboot-required"):
        out["reboot"] = "updates are installed but the server needs a reboot (tell me when it suits you)"
    return out


CHECKS = [_check_jobs, _check_prices, _check_bingx, _check_telegram, _check_model, _check_bugs, _check_server]


def problems():
    out = {}
    for check in CHECKS:
        try:
            out.update(check())
        except Exception as e:
            out["check:" + check.__name__] = "health check %s failed: %s" % (check.__name__[7:], str(e)[:80])
    return out


# ---------------------------------------------------------------- telling him
def _step(ctx, st, now):
    """One round: new problems are told once (again after REPEAT); solved ones get a short 'fixed'."""
    found = problems()
    for key, text in found.items():
        if now - st["told"].get(key, 0) > REPEAT:
            if ctx.notify("Health warning, sir: " + text + ".") is not False:
                st["told"][key] = now
    for key in [k for k in st["told"] if k not in found]:
        del st["told"][key]
        ctx.notify("Fixed, sir: the earlier problem (%s) is gone." % key)
    local = datetime.datetime.fromtimestamp(now, config.TZ)
    if (local.hour, local.minute) >= DIGEST_AT and st["digest"] != local.date():
        st["digest"] = local.date()
        crashes = events.since(24 * 3600, "tool")
        if crashes:
            ctx.notify(_digest(crashes))


def _digest(crashes):
    by_tool = collections.Counter(e[2].split(":", 1)[0] for e in crashes)
    lines = []
    for name, n in by_tool.most_common(5):
        last = [e[2] for e in crashes if e[2].startswith(name + ":")][-1].split(":", 1)[1].strip()[:80]
        lines.append("- %s: %d time%s (last: %s)" % (name, n, "" if n == 1 else "s", last))
    return "Daily check, sir: some tools failed today.\n" + "\n".join(lines)


def report():
    found = problems()
    up = (time.time() - _started) / 3600
    lines = ["Jarvis health, sir (running for %.1f h):" % up]
    lines += ["- PROBLEM: " + t for t in found.values()] or ["- Everything I check is working."]
    crashes = events.since(24 * 3600, "tool")
    model = events.since(24 * 3600, "model")
    lines.append("- Last 24 h: %d tool error%s, %d time%s no model answered." % (
        len(crashes), "" if len(crashes) == 1 else "s", len(model), "" if len(model) == 1 else "s"))
    lines.append("- Server: " + server_status())
    return "\n".join(lines)


def _cmd_health(text, m):
    return report()


def _loop(ctx):
    time.sleep(120)
    now = datetime.datetime.now(config.TZ)
    # started after the digest time: today's digest would only cover a few hours, so skip it
    st = {"told": {}, "digest": now.date() if (now.hour, now.minute) >= DIGEST_AT else None}
    while True:
        try:
            _step(ctx, st, time.time())
        except Exception as e:
            log("health", "check error:", str(e)[:150])
        time.sleep(EVERY)


def start(ctx):
    threading.Thread(target=_loop, args=(ctx,), daemon=True, name="health").start()


TOOLS = [server_status]
COMMANDS = [(re.compile(r"^\W*(?:health|sa[gğ]l[iı]k|self[- ]?check|check yourself|are you ok)\W*$", re.I),
             _cmd_health)]
