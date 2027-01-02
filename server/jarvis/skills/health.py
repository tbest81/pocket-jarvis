"""Jarvis checks himself every 5 minutes and tells him on WhatsApp when something is wrong, once, and again
when it is fixed. Silent while everything works. "health?" gives the full report at any time.

Checked: background jobs still running, live prices updating, BingX account readable, Gemini answering,
rejected requests (a bug in our set-up), disk, memory and a pending reboot. In the evening, if tools crashed
during the day, one short summary.

What he cannot tell himself is told by a watcher outside this server: every 2 minutes a signal goes to the address in
JARVIS_HEARTBEAT_URL (a healthchecks.io check). When it stops (server or Jarvis down) or says "fail" (WhatsApp cut off
for 10 minutes, or these checks stuck), that service mails him. The signal carries no data about him or his trades."""
import collections
import datetime
import os
import re
import shutil
import threading
import time
import urllib.error
import urllib.request

from .. import config, events, notify
from ..log import log

EVERY = 300                    # seconds between checks
REPEAT = 6 * 3600              # a problem that stays is mentioned again after this long
DIGEST_AT = (21, 30)           # evening summary of tool errors (only if there were any)
BEAT_EVERY = 120               # seconds between two signals to the outside watcher (it allows at most 5 a minute)
FIRST_BEAT = 120               # not at once: a Jarvis that keeps crashing at the start must not look alive
WA_DOWN = 600                  # WhatsApp reconnects by itself all the time; only a longer cut is a problem
STUCK = 1200                   # the checks above run every 5 minutes; this long without one means they hang
NOT_HEARD = 1800               # the watcher did not take our signal for this long: he is told
REBOOT = "/var/run/reboot-required"      # Ubuntu puts it there when an update needs one
JOBS = ("market", "bingx", "reminders", "school", "mail", "usage", "briefing", "telegram", "autotrade")
_started = time.time()
_expected_jobs = set()
_watch = {"checked": 0.0, "wa": 0.0, "ok": 0.0, "error": ""}       # last self-check, WhatsApp seen, signal taken, why not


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
        reboot = " A reboot is needed after updates." if os.path.exists(REBOOT) else ""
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
    if sum(time.time() - t < 3600 for t in list(bingx._refused)) > 1:
        return {"bingx": "BingX has cut me off more than once in the last hour for asking too often (%d account calls in the last 5 min); "
                         "orders wait while it does" % bingx.asked()}
    return {}


_refusals = [0]                                   # checks in a row in which BingX refused the trading key


def _check_orders():
    """The trading key is used only when there is something to do: that it is no longer taken would come out at the next trade."""
    from . import autotrade
    why = autotrade.trouble() if autotrade.mode() != "off" else ""
    _refusals[0] = _refusals[0] + 1 if why else 0
    if _refusals[0] > 1:                          # one refusal can be BingX having a bad moment
        return {"orders": "BingX does not take my trading key (%s), so I can neither open nor close trades" % why}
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
    """Only what lasts: a minute with too many questions is over before he has read it, and then he has been told already (2 Jan)."""
    fails = events.since(3600, "model")
    if len(fails) >= 3 and fails[-1][0] - fails[0][0] > 900 and fails[-1][0] > events.last_ok("model"):
        return {"model": "Gemini has not answered %d times in the last hour (Google busy or quota used up)"
                % len(fails)}
    return {}


def _check_bugs():
    """A request Google refuses (an expired key) stays a problem until a model has answered again, not until nobody asks for ten minutes."""
    now = time.time()
    bugs = [e for e in events.since(24 * 3600, "bug") if now - e[0] < EVERY * 2 or "Gemini" in e[2] and events.last_ok("model") < e[0]]
    return {"bug": "something in my set-up is broken: " + bugs[-1][2]} if bugs else {}


def _check_files():
    """A damaged file begins anew (storage.load). That is seen here by the old one that was put aside: also after another restart."""
    out, folder = {}, os.path.dirname(config.data_path("x"))
    for name in os.listdir(folder):
        if name.endswith(".broken") and time.time() - os.stat(os.path.join(folder, name)).st_ctime < 24 * 3600:
            out["file"] = "%s was damaged and begins anew, what stood in it is gone (the old one is kept as %s)%s" % (
                name[:-7], name, "; so the copying is switched OFF now and I no longer know which positions are my copies: look at BingX, "
                "then write 'trade canlı'" if name.startswith("autotrade") else "")
    try:
        with open(os.path.join(folder, "health.tmp"), "w") as f:
            f.write("x" * 5000)
        os.remove(os.path.join(folder, "health.tmp"))
    except OSError as e:
        out["write"] = "I cannot write to my disk (%s): I forget everything new at the next restart" % (e.strerror or e)
    return out


def _check_server():
    out = {}
    du = shutil.disk_usage("/")
    if du.used / du.total > 0.85:
        out["disk"] = "the server disk is %.0f%% full" % (du.used / du.total * 100)
    avail = _meminfo().get("MemAvailable", 0) / 1024
    if avail < 250:
        out["memory"] = "only %d MB of server memory is free" % avail
    if os.path.exists(REBOOT):
        out["reboot"] = "updates are installed but the server needs a reboot (tell me when it suits you)"
    return out


def _check_watch():
    if config.HEARTBEAT_URL and _watch["error"] and time.time() - max(_watch["ok"], _started) > NOT_HEARD:
        return {"watch": "the outside watcher does not get my signal (%s), so it may mail you that I am down although I am not"
                % _watch["error"]}
    return {}


CHECKS = [_check_jobs, _check_prices, _check_bingx, _check_orders, _check_telegram, _check_model, _check_bugs, _check_files, _check_server,
          _check_watch]


def problems():
    out = {}
    for check in CHECKS:
        try:
            out.update(check())
        except Exception as e:
            out["check:" + check.__name__] = "health check %s failed: %s" % (check.__name__[7:], str(e)[:80])
    return out


# ---------------------------------------------------------------- the signal to the outside watcher
def _whatsapp_up():
    """The bridge answers an empty /media with 400 while WhatsApp is connected and 503 while it is not; nothing is sent."""
    req = urllib.request.Request(config.WHATSAPP_PUSH + "/media", data=b"{}", headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=10).read()
    except urllib.error.HTTPError as e:
        return e.code == 400
    except Exception:
        return False
    return True


def _signal(why):
    """One signal: all well, or /fail with the reason. Returns what went wrong with the sending ("" = taken)."""
    if not config.HEARTBEAT_URL.startswith("https://"):
        return "the address must start with https://"
    try:
        req = urllib.request.Request(config.HEARTBEAT_URL + ("/fail" if why else ""), data=why.encode("utf-8"), method="POST")
        with urllib.request.urlopen(req, timeout=15) as r:
            body = r.read(200).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return "HTTP %d" % e.code
    except Exception as e:
        return type(e).__name__                     # never the address itself: whoever has it can send signals for us
    return "it does not know the address" if "not found" in body else ""       # healthchecks.io says so with a 200


def _beat(now):
    if _whatsapp_up():
        _watch["wa"] = now
    why = ""
    if now - _watch["wa"] > WA_DOWN:
        why = "Jarvis runs, but WhatsApp is not connected: its messages do not arrive."
    elif notify._failing[1] - notify._failing[0] > WA_DOWN:
        why = "Jarvis runs and WhatsApp is connected, but it takes none of its messages."
    elif now - _watch["checked"] > STUCK:
        why = "Jarvis runs, but its self-check is stuck."
    error = _signal(why)
    if error and error != _watch["error"]:
        log("health", "outside watcher:", error)
    _watch["error"] = error
    if not error:
        _watch["ok"] = now


def _beat_loop():
    time.sleep(FIRST_BEAT)
    while True:
        try:
            _beat(time.time())
        except Exception as e:
            log("health", "signal error:", str(e)[:150])
        time.sleep(BEAT_EVERY)


def _watch_line():
    if not config.HEARTBEAT_URL:
        return "not set up, nobody tells you when the whole server is down."
    if _watch["error"]:
        return "my signal does not get through (%s)." % _watch["error"]
    if not _watch["ok"]:
        return "on, the first signal goes out 2 min after the start."
    return "on, last signal %d min ago." % ((time.time() - _watch["ok"]) // 60)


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
        if key != "file":                                          # what was lost stays lost, however old the news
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
    lines.append("- Outside watch: " + _watch_line())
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
        _watch["checked"] = time.time()
        time.sleep(EVERY)


def start(ctx):
    _watch["checked"] = _watch["wa"] = time.time()
    if config.HEARTBEAT_URL:
        threading.Thread(target=_beat_loop, daemon=True, name="heartbeat").start()
    threading.Thread(target=_loop, args=(ctx,), daemon=True, name="health").start()


TOOLS = [server_status]
READS = {"server_status"}
COMMANDS = [(re.compile(r"^\W*(?:health|sa[gğ]l[iı]k|self[- ]?check|check yourself|are you ok)\W*$", re.I),
             _cmd_health)]
