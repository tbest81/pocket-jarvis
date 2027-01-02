"""Morning briefing on WhatsApp, and nightly learning of lasting facts from the day's chats."""
import datetime
import json
import os
import re
import threading
import time

from .. import config, llm, memory, prompt, registry, storage
from ..log import log
from . import manners

MORNING = os.environ.get("MORNING_TIME", "08:30")      # or when he is up, if that is later
LATEST, STATE = "12:30", "briefing.json"
LEARN = os.environ.get("LEARN_TIME", "03:30")
AUTO_MEMORY = os.environ.get("JARVIS_AUTO_MEMORY", "0") == "1"      # 28 Dec: "it saves things by itself all the time"
BRIEF_DEADLINE = 120

BRIEF = (
    "(automatic morning check-in) Greet me briefly, mention the day, and give one useful nudge based on what you know "
    "about me. Build the briefing in this order using the tools: first my BingX status (bingx_trade_status) titled "
    "*Trading*, with each open position's profit or loss in dollars and percent, its take profit and stop loss, "
    "anything closed in the last 24 hours and the balance, in a few short lines (one line with the balance if there "
    "is no position); then the weather in my city (get_weather), my calendar for today (calendar_events days=1), my "
    "unread important mail (check_mail, sender and subject only, at most 5), the market overview (market_overview), "
    "then headlines with get_news: turkey 3, turkey_markets 2, us 2, us_markets 2, world 3, crypto 3. Write the Turkey "
    "sections in Turkish and everything else in English. Short bold section titles with single asterisks, one line "
    "per headline, then my exams and appointments in the next 21 days (upcoming_dates) and my open tasks and "
    "reminders if there are any. Keep it under 30 lines.")


def _brief():
    res = llm.run([llm.content("user", BRIEF)], models=config.FAST_MODELS + config.STRONG_MODELS,
                  deadline_s=BRIEF_DEADLINE, system=prompt.build(registry.rules()), tools=registry.TOOLS,
                  max_calls=25)                       # the briefing calls ~13 tools
    return res.text or "Good morning, sir. (The briefing came back empty.)"


def _learn_once(ctx):
    done_n = int(storage.read_text("learn_offset.txt", "0").strip() or 0)
    rows = [json.loads(l) for l in storage.read_text("archive.jsonl").splitlines() if l.strip()]
    done_n = min(done_n, len(rows))        # a shorter archive (e.g. restored) must not stop learning for good
    # the memory list he asked to see is not news: a line he deleted since then would be learned again
    new = [r for r in rows[done_n:] if not re.match(r"\W*(?:memory|haf[ıi]za|forget)\b", r["u"], re.I)][-150:]
    if new:
        convo = "\n".join("User: %s\nJarvis: %s" % (r["u"], r["a"]) for r in new)[:30000]
        ask = ("You maintain the long-term memory about the user (%s) for a personal assistant. Current memory:\n%s\n\n"
               "New conversations:\n%s\n\nList NEW lasting facts worth remembering: preferences, plans, courses and "
               "deadlines, goals, habits, projects, and people he mentions with their role. Skip small talk, one-off "
               "questions, test messages and anything already in memory. Skip what is true only for now: trades, open "
               "positions, leverage, prices, balances, moods, and where or how he is talking to you. "
               "Never store passwords, ID numbers, banking, "
               "card or health details. One short line per fact starting with '- ' (maximum 10). If nothing is new, "
               "answer exactly NONE." % (config.OWNER_NAME, "\n".join(memory.lines()) or "(empty)", convo))
        out = llm.text_of(llm.call(ask, models=config.FAST_MODELS + config.STRONG_MODELS, deadline_s=90))
        facts = [l.strip()[2:].strip() for l in out.splitlines() if l.strip().startswith("- ")][:10]
        facts = [f for f in facts if not memory.PASSING.search(f)]
        for f in facts:
            memory.add(f)
        if facts:
            start = len(memory.lines()) - len(facts)
            ctx.notify("I learned this from our chats:\n" + "\n".join("%d. %s" % (start + i + 1, f) for i, f in enumerate(facts))
                       + "\nTo remove one, send: forget NUMBER")
    storage.write_text("learn_offset.txt", str(len(rows)))


def _at(hhmm):
    h, m = hhmm.split(":")
    return int(h), int(m)


def _is_time(now):
    """He gets it when he is up, not at half past eight into his sleep. Where nothing can tell whether he is, at MORNING sharp."""
    st, clock = storage.load(STATE, None), (now.hour, now.minute)
    if st is None and clock > _at(MORNING):                 # the first start after an update, later in the day: he has had it already
        st = {"sent": now.date().isoformat()}
        storage.save(STATE, st)
    if not _at(MORNING) <= clock <= _at(LATEST) or (st or {}).get("sent") == now.date().isoformat():
        return False
    if manners.unwanted("morning"):
        return False
    up = manners.is_up(now.timestamp())
    return bool(up) or clock == _at(LATEST if up is False else MORNING)


def _tick(ctx, st, now):
    """One look at the clock (every 20 s): the briefing once in the morning, learning once in the 30 minutes after
    LEARN (at most 3 tries if it fails), only with JARVIS_AUTO_MEMORY=1. st keeps what was done today."""
    if _is_time(now):
        storage.save(STATE, {"sent": now.date().isoformat()})
        try:
            getattr(ctx, "sure", ctx.notify)(_brief())
        except Exception as e:
            log("briefing", "failed:", str(e)[:150])
            ctx.notify("Good morning, sir. My briefing failed today (%s)." % str(e)[:80])
    if not AUTO_MEMORY:                        # memory holds only what he asked for
        return
    h, m = _at(LEARN)
    if now.hour == h and m <= now.minute < m + 30 and st["learned"] != now.date():
        st["tries"] += 1
        try:
            _learn_once(ctx)
            st["learned"] = now.date()
        except Exception as e:
            log("briefing", "learning failed:", str(e)[:150])
            if st["tries"] >= 3:
                st["learned"] = now.date()
    elif st["learned"] == now.date():
        st["tries"] = 0


def _loop(ctx):
    st = {"learned": None, "tries": 0}
    while True:
        _tick(ctx, st, datetime.datetime.now(config.TZ))
        time.sleep(20)


def start(ctx):
    threading.Thread(target=_loop, args=(ctx,), daemon=True, name="briefing").start()
