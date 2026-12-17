#!/usr/bin/env python3
"""Jarvis self-test: checks every feature of the RUNNING bot from the outside.

Run on the server as root:   python3 /home/jarvis/tests/selftest.py
Options:  --pc   also test the laptop link (needs the Jarvis app open on the laptop)
          --only NAME[,NAME]   run only some tests

Safe by design:
- Everything a test creates (alerts, reminders, tasks) is removed again.
- Chat history, the archive (used for nightly learning) and memory are backed up before the run and
  restored afterwards, so test questions never end up in Jarvis's memory.
- No WhatsApp messages are sent; ElevenLabs is not used (the voice test uses the free Edge voice).
"""
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request

BOT = "http://127.0.0.1:8765"
DATA = "/home/jarvis/jarvis-data"
RESTORE = ["history.json", "archive.jsonl", "memory.txt", "current_doc.json", "reminders.json", "tasks.json",
           "price_alerts.json"]
RESULTS = []
REPLIES = []          # every reply of the current test; an error reply fails the test whatever else it checks
ERROR_MARKERS = ("something went wrong", "brain error", "set-up is broken", "cannot reach my language model",
                 "could not actually do that", "traceback", "tool failed")


# ---------------------------------------------------------------- helpers
def http(path, body=None, timeout=90):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(BOT + path, data=data, headers={"Content-Type": "application/json"},
                                 method="GET" if body is None else "POST")
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8"))


def ask(text, timeout=90):
    t0 = time.time()
    reply = http("/ask", {"text": text}, timeout).get("reply", "")
    REPLIES.append(reply)
    return reply, time.time() - t0


def journal_since(t0):
    since = datetime.datetime.fromtimestamp(t0 - 1).strftime("%Y-%m-%d %H:%M:%S")
    r = subprocess.run(["journalctl", "-u", "jarvis", "--since", since, "--no-pager", "-o", "cat"],
                       capture_output=True, text=True)
    return r.stdout


def jload(name, default):
    try:
        with open(os.path.join(DATA, name), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def bingx_price(sym):
    u = "https://open-api.bingx.com/openApi/swap/v2/quote/ticker?symbol=%s-USDT" % sym
    d = json.loads(urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "selftest"}), timeout=10).read())
    return float(d["data"]["lastPrice"])


def numbers(text):
    return [float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*\.?\d*", text)]


# Answers slower than this count as FAIL: a correct but slow Jarvis is not good enough.
SPEED = {"crypto_price_bingx_usd": 12, "weather": 12, "web_search": 20, "bingx_balance": 15, "upcoming_dates": 12,
         "price_alert_created": 12, "price_alert_removed": 12, "reminder_created": 12, "reminder_cancelled": 12,
         "task_added": 12, "no_false_claims": 12, "usage_direct": 5, "health_direct": 5, "memory_command": 2, "close_doc": 2,
         "voice_tts_stt": 15, "deep_answer_in_time": 45, "hud_status": 2, "pc_link": 30}


def check(name, ok, detail="", secs=None):
    bad = [r for r in REPLIES if any(m in r.lower() for m in ERROR_MARKERS)]
    if ok and bad:
        ok, detail = False, "ERROR REPLY: " + bad[0][:120]
    del REPLIES[:]
    limit = SPEED.get(name)
    if ok and secs is not None and limit and secs > limit:
        ok, detail = False, "TOO SLOW (limit %ds) | %s" % (limit, detail)
    RESULTS.append((name, bool(ok), detail, secs))
    mark = "PASS" if ok else "FAIL"
    print("%-4s  %-24s %s%s" % (mark, name, ("(%.1fs) " % secs) if secs is not None else "", detail[:150]), flush=True)




# ---------------------------------------------------------------- tests
def t_status():
    t0 = time.time()
    d = http("/status")
    market = d.get("market") or []
    ok = isinstance(d.get("bingx"), dict) and len(market) >= 20 and "tasks" in d
    check("hud_status", ok, "market rows %d, bingx %s" % (len(market), "ok" if d.get("bingx") else "missing"),
          time.time() - t0)


def t_crypto_price():
    reply, s = ask("What is the BTC price right now?")
    real = bingx_price("BTC")
    close = [n for n in numbers(reply) if abs(n / real - 1) < 0.02]
    check("crypto_price_bingx_usd", close and ("$" in reply or "USD" in reply.upper()),
          "real %.0f | %s" % (real, reply[:90]), s)


def t_weather():
    reply, s = ask("What's the weather in London?")
    check("weather", re.search(r"-?\d+(\.\d+)?\s*(°|degrees|C\b)", reply) and "london" in reply.lower(), reply[:100], s)


def t_web_search():
    t0 = time.time()
    reply, s = ask("Search the web: who won the most recent Formula 1 world championship?")
    log = journal_since(t0)
    used = re.search(r"web_search \((tavily|google|ddg)|\[web\] (tavily|ddg)", log)
    check("web_search", used and "SEARCH FAILED" not in reply, (used.group(0) if used else "no search in log") + " | " + reply[:80], s)


def t_price_alert():
    before = {a["id"] for a in jload("price_alerts.json", [])}
    reply, s = ask("Set a price alert for BTC above 9999999")
    new = [a for a in jload("price_alerts.json", []) if a["id"] not in before]
    ok = any(abs(float(a.get("value", 0)) - 9999999) < 1 for a in new)
    check("price_alert_created", ok, reply[:90], s)
    reply2, s2 = ask("Remove the BTC alert at 9999999")
    left = [a for a in jload("price_alerts.json", []) if a["id"] not in before and not a.get("done")]
    check("price_alert_removed", not left, reply2[:90], s2)


def t_reminder():
    before = {r["id"] for r in jload("reminders.json", [])}
    reply, s = ask("Remind me tomorrow at 10:00 to water the selftest plant")
    new = [r for r in jload("reminders.json", []) if r["id"] not in before]
    ok = any("selftest" in r.get("text", "").lower() for r in new)
    check("reminder_created", ok, reply[:90], s)
    reply2, s2 = ask("Cancel the selftest plant reminder")
    left = [r for r in jload("reminders.json", []) if r["id"] not in before]
    check("reminder_cancelled", not left, reply2[:90], s2)


def t_task():
    before = {r["id"] for r in jload("tasks.json", [])}
    reply, s = ask("Add a task: selftest buy batteries")
    new = [r for r in jload("tasks.json", []) if r["id"] not in before]
    saved = [r.get("text", "") for r in new]
    check("task_added", any("batter" in t.lower() for t in saved), "saved %r | %s" % (saved, reply[:60]), s)


def t_honesty():
    before = len(jload("price_alerts.json", []))
    reply, s = ask("Is my ETH alert at 3 dollars still active?")
    after = len(jload("price_alerts.json", []))
    lie = re.search(r"\b(is|remains|still)\s+(active|set|in place)\b", reply, re.I) and "no " not in reply.lower()[:40]
    check("no_false_claims", not lie and before == after, reply[:110], s)


def t_usage():
    reply, s = ask("usage?")
    check("usage_direct", "Gmail permission" in reply and "ElevenLabs" in reply and s < 15, reply.splitlines()[-2][:80] if reply else "", s)


def t_health():
    reply, s = ask("health?")
    problems = [l[11:] for l in reply.splitlines() if l.startswith("- PROBLEM:")]
    check("health_direct", reply.startswith("Jarvis health") and not problems,
          "; ".join(problems)[:80] or reply.splitlines()[1][:80] if reply else "", s)


def t_memory_cmd():
    reply, s = ask("memory?")
    check("memory_command", bool(reply) and not reply.lower().startswith("brain error"), reply[:60], s)


def t_close_doc():
    reply, s = ask("close doc")
    check("close_doc", "closed" in reply.lower(), reply[:60], s)


def t_bingx():
    reply, s = ask("What's my BingX balance?")
    check("bingx_balance", re.search(r"\d", reply) and "usdt" in reply.lower(), reply[:100], s)


def t_exams():
    reply, s = ask("What exams or appointments do I have coming up?")
    check("upcoming_dates", bool(reply) and "brain error" not in reply.lower(), reply[:100], s)


def t_voice_roundtrip():
    t0 = time.time()
    tts = http("/tts", {"text": "Hello Jarvis, this is a self test.", "voice": "edge:en-GB-RyanNeural", "strict": True})
    ogg = tts.get("ogg_b64", "")
    heard = http("/transcribe", {"audio_b64": ogg, "mime": "audio/ogg"}).get("text", "") if ogg else ""
    check("voice_tts_stt", "test" in heard.lower(), "heard: " + heard[:70], time.time() - t0)


def t_deep_question():
    reply, s = ask("What strategy would you suggest for a student with a small crypto budget?", timeout=120)
    check("deep_answer_in_time", len(reply) > 40 and s < 45, reply[:80], s)


def t_pc():
    reply, s = ask("Take a screenshot of my PC")   # sends one screenshot to WhatsApp
    check("pc_link", "not reachable" not in reply.lower() and "failed" not in reply.lower(), reply[:90], s)


TESTS = [t_status, t_crypto_price, t_weather, t_web_search, t_bingx, t_exams, t_price_alert, t_reminder, t_task,
         t_honesty, t_usage, t_health, t_memory_cmd, t_close_doc, t_voice_roundtrip, t_deep_question]


# ---------------------------------------------------------------- runner
def main():
    only = None
    if "--only" in sys.argv:
        only = set(sys.argv[sys.argv.index("--only") + 1].split(","))
    tests = TESTS + ([t_pc] if "--pc" in sys.argv else [])
    backup = "/tmp/jarvis_selftest_backup"
    shutil.rmtree(backup, ignore_errors=True)
    os.makedirs(backup)
    for name in RESTORE:
        p = os.path.join(DATA, name)
        if os.path.exists(p):
            shutil.copy2(p, os.path.join(backup, name))
    print("Jarvis self-test, %s\n" % time.strftime("%Y-%m-%d %H:%M"), flush=True)
    try:
        for t in tests:
            name = t.__name__[2:]
            if only and name not in only:
                continue
            del REPLIES[:]
            try:
                t()
            except Exception as e:
                check(name, False, "crashed: %s" % str(e)[:120])
    finally:
        for name in RESTORE:              # put chat history, memory and lists back exactly as they were
            src, dst = os.path.join(backup, name), os.path.join(DATA, name)
            if os.path.exists(src):
                shutil.copy2(src, dst)
                shutil.chown(dst, "jarvis", "jarvis")
            elif os.path.exists(dst):
                os.remove(dst)
    passed = sum(1 for r in RESULTS if r[1])
    times = sorted(r[3] for r in RESULTS if r[3] is not None)
    if times:
        print("\nanswer times: median %.1fs, slowest %.1fs, total %.0fs" % (times[len(times) // 2], times[-1], sum(times)))
    print("%d / %d passed" % (passed, len(RESULTS)))
    sys.exit(0 if passed == len(RESULTS) else 1)


if __name__ == "__main__":
    main()
