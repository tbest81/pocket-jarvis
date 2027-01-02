#!/usr/bin/env python3
"""Jarvis self-test: checks every feature of the RUNNING bot from the outside.

Run on the server as root:   bash deploy.sh check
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
           "price_alerts.json", "shopping.json", "manners.json", "mind.json", "coach.json", "spending.json"]
RESULTS = []
REPLIES = []          # every reply of the current test; an error reply fails the test whatever else it checks
ERROR_MARKERS = ("something went wrong", "brain error", "set-up is broken", "cannot reach my language model",
                 "could not actually do that", "traceback", "tool failed",
                 "google is not answering", "google şu an bana cevap vermiyor",
                 "quicker than google", "izin verdiğinden hızlı")
NO_ANSWER = ERROR_MARKERS[-4:]
PACE = 8              # questions in a minute: Google counts, and each one is two or three requests to it (2 Jan: 25 at once were too many)
_asked = []


def breathe():
    """Waits until this question is no more than the eighth of the last minute."""
    while len(_asked) >= PACE and time.time() - _asked[-PACE] < 60:
        time.sleep(1)
    _asked.append(time.time())


def no_answer(reply):
    return any(x in reply.lower() for x in NO_ANSWER)


# ---------------------------------------------------------------- helpers
def http(path, body=None, timeout=90):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(BOT + path, data=data, headers={"Content-Type": "application/json"},
                                 method="GET" if body is None else "POST")
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8"))


def ask(text, timeout=90):
    for again in (True, False):
        breathe()
        t0 = time.time()
        reply = http("/ask", {"text": text}, timeout).get("reply", "")
        if not (again and no_answer(reply)):
            break
        print("      ... Google says: too many questions, going on in a minute", flush=True)
        time.sleep(60)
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
         "where_he_is": 12, "nearest_shop": 12, "shopping_list": 12, "bought": 12, "call_in_minutes": 12,
         "when_i_get_home": 12, "mail": 20, "spending": 12, "spent_in_all": 12,
         "leave_me_alone": 12, "what_to_study": 20, "what_i_missed": 20,
         "trade_state": 10, "knows_his_day": 20, "knows_tomorrow": 20, "voice_tts_stt": 15,
         "deep_answer_in_time": 45, "hud_status": 2, "pc_link": 30}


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
def t_services():
    names = ["jarvis", "jarvis-wa", "jarvis-call", "jarvis-home", "tailscaled"]
    got = subprocess.run(["systemctl", "is-active"] + names, capture_output=True, text=True).stdout.split()
    bad = ", ".join("%s %s" % x for x in zip(names, got) if x[1] != "active")
    check("services", got == ["active"] * 5, bad or ("all five run" if got else "systemd does not answer"))


def t_calls():
    d = json.loads(urllib.request.urlopen("http://127.0.0.1:8771/state", timeout=5).read())
    check("phone_calls", d.get("connected"), "connected to WhatsApp" if d.get("connected") else "not connected")


def t_home_assistant():
    req = urllib.request.Request("http://127.0.0.1:8123/manifest.json",
                                 headers={"X-Forwarded-For": "203.0.113.9", "X-Forwarded-Proto": "https"})
    check("home_assistant", urllib.request.urlopen(req, timeout=5).status == 200, "lets the phone in")


def t_where():
    st = jload("where.json", {})
    fix, now = st.get("fix") or {}, time.time()
    heard = max([fix.get("t", 0)] + [v[1] for v in (st.get("phone") or {}).values()])
    reply, s = ask("where am i")
    known = (st.get("at") or {}).get("name")
    check("where_he_is", fix and now - heard < 6 * 3600 and (not known or known in reply.lower() or "ev" in reply.lower()),
          "phone heard %d min ago, place known to %d m, sensors: %s | %s" % (
              (now - heard) / 60, fix.get("acc", 0), ", ".join(sorted(st.get("phone") or {})) or "none", reply[:60]), s)


def t_shops():
    n = sum(len(c["rows"]) for c in jload("shops.json", {}).values())
    reply, s = ask("where is the nearest market")
    check("nearest_shop", n > 0 and re.search(r"\d", reply), "%d shops known | %s" % (n, reply[:80]), s)


def t_shopping():
    reply, s = ask("selftest sütüm bitmiş")
    there = [i["text"] for i in jload("shopping.json", {}).get("items", [])]
    check("shopping_list", any("süt" in x.lower() for x in there), "%s | %s" % (", ".join(there), reply[:70]), s)
    reply, s = ask("sütü aldım")
    there = [i["text"] for i in jload("shopping.json", {}).get("items", [])]
    check("bought", not any("süt" in x.lower() for x in there), reply[:80], s)


def t_in_minutes():
    before = {r["id"] for r in jload("reminders.json", [])}
    reply, s = ask("call me in 90 minutes and say selftest")
    new = [r for r in jload("reminders.json", []) if r["id"] not in before]
    away = [(datetime.datetime.fromisoformat(r["when"]).timestamp() - time.time()) / 60 for r in new if "when" in r]
    check("call_in_minutes", len(away) == 1 and 87 <= away[0] <= 91 and new[0].get("call"), "in %s min | %s" % (
        ", ".join("%.0f" % a for a in away) or "-", reply[:80]), s)
    reply, s = ask("remind me to check the selftest when i get home")
    new = [r for r in jload("reminders.json", []) if r["id"] not in before and r.get("place") == "home"]
    check("when_i_get_home", new, reply[:90], s)


def t_spending():
    before = {r["id"] for r in jload("spending.json", [])}
    reply, s = ask("selftest markete 7 euro verdim")
    new = [r for r in jload("spending.json", []) if r["id"] not in before]
    check("spending", len(new) == 1 and new[0]["amount"] == 7, "%s | %s" % (new and new[0]["what"], reply[:80]), s)
    reply, s = ask("bu ay ne kadar harcadım")
    check("spent_in_all", "7" in reply or "yedi" in reply.lower(), reply[:100], s)


def t_manners():
    reply, s = ask("bana bugün kimya sorma artık ya")
    st = jload("manners.json", {})
    check("leave_me_alone", st.get("never") or st.get("quiet", 0) > time.time(), reply[:90], s)


def t_study():
    reply, s = ask("what should i study today")
    check("what_to_study", len(reply) > 20, reply[:140], s)


def t_missed():
    reply, s = ask("what did i miss")
    check("what_i_missed", len(reply) > 8, reply[:140], s)


def t_mail():
    reply, s = ask("do i have unread mails")
    check("mail", reply and not re.search("fail|could not|permission", reply, re.I), "read" if reply else "", s)


def t_trades():
    reply, s = ask("trade durum")
    check("trade_state", reply and "Bu komutu anlamadım" not in reply and "çalışmadı" not in reply, reply.splitlines()[0][:80], s)


def t_day():
    reply, s = ask("bugün ne yaptım")
    check("knows_his_day", len(reply) > 20 and not reply.startswith("*Bugün"), reply[:140], s)
    reply, s = ask("what's tomorrow")
    check("knows_tomorrow", len(reply) > 12, reply[:140], s)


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


TESTS = [t_services, t_calls, t_home_assistant, t_where, t_shops, t_shopping, t_in_minutes, t_spending, t_manners, t_study, t_missed,
         t_day, t_mail,
         t_trades, t_status, t_crypto_price, t_weather, t_web_search, t_bingx, t_exams, t_price_alert, t_reminder,
         t_task, t_honesty, t_usage, t_health, t_memory_cmd, t_close_doc, t_voice_roundtrip, t_deep_question]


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
