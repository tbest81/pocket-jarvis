"""Reminders (sent on WhatsApp at the right time, or when he comes to a place or leaves it, and followed by a call when he asked for one
or has not seen it) and a simple task list."""
import datetime
import re
import threading
import time

from .. import config, storage, words
from ..claims import did, live, sentences, state
from ..log import log

REM, TASKS = "reminders.json", "tasks.json"


def _now():
    return datetime.datetime.now(config.TZ)


_SPAN = re.compile(r"\+ ?(\d+(?:\.\d+)?) ?(m|min|minutes?|dk|dakika|h|hours?|saat)?", re.I)


def _time(when, now):
    """What the small models write for a time: "+5", "+5 minutes", "2027-01-03 09:00", and "09:00" for the next nine o'clock."""
    m = _SPAN.fullmatch(when)
    if m:
        return now + datetime.timedelta(minutes=min(float(m[1]) * (60 if (m[2] or "m")[0].lower() in "hs" else 1), 400 * 1440))
    if re.fullmatch(r"\d{1,2}:\d\d", when):
        dt = now.replace(hour=int(when.split(":")[0]), minute=int(when[-2:]), second=0, microsecond=0)
        return dt if dt > now else dt + datetime.timedelta(days=1)
    return datetime.datetime.fromisoformat(when)


def set_reminder(when: str, text: str, call: bool = False, repeat: str = "") -> str:
    """Schedule a reminder. when: "+N" for "in N minutes" (in an hour: "+60"), otherwise the local date and time YYYY-MM-DDTHH:MM (work
    it out from the current local time in the prompt). text: what to remind him about, in his language. call: true only when he wants to be
    called, phoned or woken up at that time; then his phone rings. repeat: "day", "weekday" (Monday to Friday) or "week" when he wants it
    again and again ("her gün", "every morning", "every Monday"); when is the first time."""
    from . import phone
    now, when, text, repeat = _now(), str(when).strip(), str(text), _again(repeat)
    try:
        dt = _time(when, now)
    except (ValueError, OverflowError):
        return "Error: use +N for in N minutes, or the format YYYY-MM-DDTHH:MM."
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=config.TZ)
    if dt.astimezone(config.TZ).hour >= config.DAY_BEGINS and a_day_late(dt.astimezone(config.TZ).date(), now):
        dt -= datetime.timedelta(days=1)
    if repeat and dt <= now:                    # "every day at nine", said at ten: from tomorrow on
        dt = datetime.datetime.fromisoformat(_next_time({"when": dt.isoformat(), "repeat": repeat}, now))
    dt = dt if repeat else _on_its_day(dt, text, call, now)
    wrong = "" if repeat or _moved(text, call, dt) else _not_what_he_said(dt, now)
    if wrong:
        return wrong
    if dt <= now - datetime.timedelta(minutes=2):
        return "FAILED - not set: that time is in the past. Do not take another day by yourself: ask him when he wants it."
    dt = max(dt, now)                           # "in a minute", said at 21:27:55, was 21:28 and over before it was set
    same, old = _stands(text, call, dt, repeat)
    if same:
        return "Reminder %d for that stands already at this time, so it was not set twice. Tell him that it is set." % same["id"]
    nid = _add({"when": dt.isoformat(), "text": text.strip(), **({"call": True} if call else {}), **({"repeat": repeat} if repeat else {})})
    if old:
        cancel_reminder(old["id"])
    days = (dt.astimezone(config.TZ).date() - now.date()).days
    said = "Reminder %d set for %s (%s, %s from now)%s.%s" % (
        nid, dt.strftime("%Y-%m-%d %H:%M"), {0: "today",
                1: "TOMORROW, say so" if dt.hour >= config.DAY_BEGINS else "the coming night"}.get(days, dt.strftime("%A")),
        _how_long((dt - now).total_seconds()),
                " and then %s at the same time, until he wants no more of it" % EACH[repeat] if repeat else "",
        " His phone will ring then." if call else "")
    if old:
        said += " The one for %s (number %d) was taken out, because he changed his mind about it." % (_at(old), old["id"])
    late = _too_late_for(dt) if call and phone.WAKE.search(text) else ""
    said += late
    if repeat or old or late:
        return said                             # this needs a word more, so the model says it
    tr, en = (words.when(dt.astimezone(config.TZ), now, x) for x in (True, False))
    if call and phone.WAKE.search(text):
        return words.done(said, [words.up("%s uyandırırım efendim." % tr), words.up("%s arayıp sizi kaldırırım efendim." % tr)],
                          ["I'll wake you %s, sir." % en, "I'll ring you out of bed %s, sir." % en])
    if call:
        return words.done(said, [words.up("%s arıyorum efendim." % tr), words.up("%s ararım efendim." % tr)],
                          ["I'll ring you %s, sir." % en, words.up("%s, sir. I'll ring you." % en)])
    return words.done(said, [words.up("%s hatırlatırım efendim." % tr), words.up("%s aklınıza getiririm efendim." % tr)],
                      ["I'll remind you %s, sir." % en, words.up("%s, sir. I'll remind you." % en)])


_ONES = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
         "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "bi": 1, "bir": 1, "iki": 2, "üç": 3, "dört": 4, "beş": 5,
         "altı": 6, "yedi": 7, "sekiz": 8, "dokuz": 9, "on": 10, "yirmi": 20, "otuz": 30, "kırk": 40, "elli": 50}
_N = r"(\d+(?:[.,]\d+)?|%s)" % "|".join(_ONES)
_IN = re.compile(r"\bin (?:about |like )?%s ?(min|hour|hr)\w*|"
                 r"\b%s ?(dk|dakika|saat|sa)(?: ?(?:sonra|i[çc]inde)|['’]?ya\b)" % (_N, _N), re.I)
_HALF = re.compile(r"\bin half an hour\b|\byar[ıi]m saat (?:sonra|i[çc]inde)", re.I)
_TOMORROW = re.compile(r"\b(?:tomorrow|tmrw|yar[ıi]n\w*|sabah\w*|morning|ak[şs]am\w*|evening)\b", re.I)
_OTHER_DAY = re.compile(r"day after|g[üu]n sonra|in \w+ days|[öo]b[üu]r|(?:mon|tues|wednes|thurs|fri|satur|sun)day|pazartesi|"
                        r"sal[ıi]\b|[çc]ar[şs]amba|per[şs]embe|\bcuma|\bpazar\b|\d/\d|\d\.\d{1,2}\.\d", re.I)
_DAY = re.compile(r"tomorrow|tmrw|\bnext\b|\bday\b|daily|every|(?:mon|tues|wednes|thurs|fri|satur|sun)day|morning|yar[ıi]n|[öo]b[üu]r|"
                  r"\bg[üu]n|ertesi|haftaya|pazartesi|sal[ıi]|[çc]ar[şs]amba|per[şs]embe|cuma|pazar|sabah|\d{1,2}[./]\d{1,2}[./]|"
                  r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b|ocak|[şs]ubat|mart|nisan|may[ıi]s|haziran|temmuz|"
                  r"a[ğg]ustos|eyl[üu]l|ekim|kas[ıi]m|aral[ıi]k", re.I)


def _how_long(seconds):
    m = round(max(0, seconds) / 60)
    return "%d min" % m if m < 120 else "%d h %02d min" % divmod(m, 60) if m < 2880 else "%d days" % (m // 1440)


def _in_minutes(text):
    """"call me in two minutes", "3 dk sonra ara": how many, when he names exactly one such time."""
    hits = [(a or c, b or d) for a, b, c, d in _IN.findall(text)]
    if _HALF.search(text):
        return 30 if not hits else None
    if len(hits) != 1:
        return None
    n, unit = hits[0]
    n = float(n.replace(",", ".")) if n[0].isdigit() else _ONES.get(n.lower())
    return n and n * (1 if unit.lower() in ("min", "dk", "dakika") else 60)


def _stands(text, call, dt, repeat):
    """(the same one that is set already, the one he wants in another place): "wake me at nine" - "no, make it ten" are one call and not
    two. Only what was set in the last half hour and is about the same thing is taken out."""
    from .. import brain
    from . import manners, phone
    words_of, same, old = manners.stems(text), None, None
    for i in storage.load(REM, []):
        if i["sent"] or "when" not in i or bool(i.get("call")) != bool(call) or i.get("whole"):
            continue
        theirs = manners.stems(i["text"])
        if not (call and phone.WAKE.search(text) and phone.WAKE.search(i["text"]) or words_of == theirs
                or len(words_of & theirs) * 2 > min(len(words_of), len(theirs)) > 0):
            continue
        if abs((datetime.datetime.fromisoformat(i["when"]) - dt).total_seconds()) < 90 and i.get("repeat", "") == repeat:
            same = i
        elif time.time() - i.get("made", 0) < 1800 and words.changed(brain.CURRENT.get("text", "") or ""):
            old = i
    return same, old


EACH = {"day": "every day", "weekday": "every day from Monday to Friday", "week": "every week"}
_EACH = (("weekday", re.compile(r"\b(?:every|each) (?:week|working )day|\bon (?:weekdays|working days)|hafta i[çc]i", re.I)),
         ("week", re.compile(r"\b(?:every|each) (?:week\b|(?:mon|tues|wednes|thurs|fri|satur|sun)day)|\bweekly\b|"
                             r"\bher (?:hafta|pazar|sal[ıi]|[çc]ar[şs]amba|per[şs]embe|cuma)", re.I)),
         ("day", re.compile(r"\b(?:every|each) (?:day|morning|evening|night|noon)|\bdaily\b|"
                            r"\bher (?:g[üu]n|sabah|ak[şs]am|gece|[öo][ğg]len)", re.I)))


def _again(repeat):
    """What the model says, or else what he said himself: "every day" must not become a single time."""
    from .. import brain
    said = {"daily": "day", "weekdays": "weekday", "weekly": "week"}.get(str(repeat).strip().lower(), str(repeat).strip().lower())
    return said if said in EACH else next((k for k, rx in _EACH if rx.search(brain.CURRENT.get("text", "") or "")), "")


def _next_time(item, now):
    """When a repeated one comes again: the same hour by the clock on the wall, on the next day that is ahead."""
    t = datetime.datetime.fromisoformat(item["when"]).astimezone(config.TZ)
    for n in range(1, 400):
        d = t.date() + datetime.timedelta(days=n * (7 if item["repeat"] == "week" else 1))
        at = datetime.datetime(d.year, d.month, d.day, t.hour, t.minute, tzinfo=config.TZ)
        if at > now and (item["repeat"] != "weekday" or d.weekday() < 5):
            return at.isoformat()


def _too_late_for(dt):
    """He wants to be woken at nine, and his exam begins at half past eight: he is told."""
    from . import school
    for e in school.upcoming(True) + school.upcoming(False):
        if e.get("timed") and e["ts"] and dt.timestamp() - 5 * 3600 < e["ts"] < dt.timestamp() + 45 * 60:
            at = datetime.datetime.fromtimestamp(e["ts"], config.TZ).strftime("%H:%M")
            return " BUT that is too late for what he has that day: %s at %s. Tell him so, and offer an earlier time." % (e["title"], at)
    return ""


def a_day_late(day, now):
    """01:30 on Saturday: "wake me up at nine tomorrow" is said of the morning that comes now, and a model that looks at the calendar takes
    Sunday. So it is when he has not slept yet, said tomorrow and named no other day."""
    from .. import brain
    from . import where
    text = brain.CURRENT.get("text", "") or ""
    return ((day - now.date()).days == 1 and bool(_TOMORROW.search(text)) and not _OTHER_DAY.search(text)
            and where.still_up(now.timestamp()))


_TODAY = re.compile(r"\bbug[üu]n|\bbu (?:ak[şs]am|gece)|\btoday\b|\btonight\b|\bthis (?:evening|afternoon)\b|\b[şs]imdi\b|\bnow\b", re.I)


def _moved(text, call, dt):
    """The one he moves with "yok 10 olsun", when he names no day with it."""
    from .. import brain
    said = brain.CURRENT.get("text", "") or ""
    if _DAY.search(said) or _TODAY.search(said) or _in_minutes(said) is not None:
        return None
    return _stands(text, call, dt, "")[1]


def _on_its_day(dt, text, call, now):
    """"Wake me at nine tomorrow" - "no, make it ten": that is ten o'clock tomorrow, whatever day the model takes."""
    old = _moved(text, call, dt)
    if not old:
        return dt
    day = datetime.datetime.fromisoformat(old["when"]).astimezone(config.TZ).date()
    there = dt.astimezone(config.TZ).replace(year=day.year, month=day.month, day=day.day)
    return there if there > now else dt


def _not_what_he_said(dt, now):
    """31 Dec, 21:28: "call me in a minute" was past by the time it was set, the model took the same time of the next day, and his phone
    rang 24 hours later about the milk. So the time is held against his own words."""
    from .. import brain
    text = brain.CURRENT.get("text", "") or ""
    away, said = (dt - now).total_seconds() / 60, _in_minutes(text)
    if _DAY.search(text):
        return ""
    if said and away > said + 12 * 60:
        return "FAILED - not set: that is %s away, but he said in %g minutes. Call this again with when=\"+%g\"." % (
            _how_long(away * 60), said, said)
    if 22 * 60 < away <= 24 * 60 and re.search(r"\d", text):
        return ("FAILED - not set: that is tomorrow, %s from now, and he has named no day. If that time has only just passed, use \"+0\"; "
                "otherwise ask him whether he means tomorrow." % _how_long(away * 60))
    return ""


def remind_at(place: str, text: str, leaving: bool = False, call: bool = False) -> str:
    """Remind him when he comes to a place he has named (home, school, gym ...), or with leaving=true when he leaves it: "when I get home",
    "okula varınca", "evden çıkınca". text: what to remind him about, in his language. call: true only when he wants to be phoned then.
    For something he has to buy use need_to_buy."""
    from . import where                         # it is loaded after this module
    st = where._load()
    if not st["on"] or not st["fix"]:
        return "Error: his phone does not tell where he is, so this is not possible. Offer him a reminder at a time."
    name = where.known(place)
    if not name:
        return "Error: he has not named that place. When he is there he can write \"this is %s\". The places he has named: %s." % (
            str(place)[:40], ", ".join(p["name"] for p in st["places"]) or "none")
    from . import manners
    for i in storage.load(REM, []):
        if not i["sent"] and i.get("place") == name and "when" not in i and i.get("leaving", False) == bool(leaving) and (
                manners.stems(i["text"]) == manners.stems(text) and bool(i.get("call")) == bool(call)):
            return "Reminder %d for that stands already, so it was not set twice. Tell him that it is set." % i["id"]
    nid = _add({"place": name, "leaving": bool(leaving), "set": time.time(), "text": text.strip(), **({"call": True} if call else {})})
    there = not leaving and st["at"]["name"] == name
    said = "Reminder %d set for when he %s %s%s.%s" % (
        nid, "leaves" if leaving else "gets to", name, " the next time; he is there now" if there else "",
        " His phone will ring then." if call else "")
    if there or name not in ("home", "school"):
        return said                                 # this needs a word more, so the model says it
    tr = {"home": ("Eve gelince", "Evden çıkarken"), "school": ("Okula varınca", "Okuldan çıkarken")}[name][bool(leaving)]
    return words.done(said, ["%s hatırlatırım efendim." % tr, "%s söylerim efendim." % tr],
                      ["I'll remind you when you %s, sir." % {("home", False): "get home", ("home", True): "leave home"}.get(
                          (name, bool(leaving)), "leave school" if leaving else "get to school")])


def _add(item):
    from .. import brain
    if brain.CURRENT.get("text"):
        item = {**item, "tr": words.turkish()}
    with storage.lock(REM):
        items = storage.load(REM, [])
        nid = max([i["id"] for i in items] + [0]) + 1
        items = [i for i in items if not i["sent"] or i.get("sent_at", 0) > time.time() - 60 * 86400 or i["id"] == nid - 1]
        items.append({"id": nid, "sent": False, "made": time.time(), **item})
        storage.save(REM, items)
    return nid


def say_now(text, whole, wait, spot):
    """A reminder Jarvis thought of himself. whole: the message. He is called when he has not seen it after so many seconds, as long as he
    is still at that spot."""
    return _add({"when": _now().isoformat(), "text": text, "whole": whole, "wait": wait, "spot": spot})


def _at(i):
    if "when" not in i:
        return "when he %s %s" % ("leaves" if i.get("leaving") else "gets to", i["place"])
    return i["when"][:16].replace("T", " ") + (" and then " + EACH[i["repeat"]] if i.get("repeat") else "")


def _places():
    """The reminders for a place he has just come to or left are due now."""
    from . import where
    due = [i["id"] for i in storage.load(REM, []) if "place" in i and "when" not in i and not i["sent"]
           and (where.went if i.get("leaving") else where.came)(i["place"], i["set"])]
    for rid in due:
        _mark(rid, when=_now().isoformat())


def list_reminders() -> str:
    """List his pending reminders with their numbers."""
    items = [i for i in storage.load(REM, []) if not i["sent"]]
    if not items:
        return "No pending reminders."
    return "\n".join("%d: %s - %s%s" % (i["id"], _at(i), i["text"], " (by phone)" if i.get("call") else "")
                     for i in items)


def cancel_reminder(reminder_id: int) -> str:
    """Cancel a pending reminder by its number (call list_reminders first if you do not know it)."""
    with storage.lock(REM):
        items = storage.load(REM, [])
        hit = _meant([i for i in items if not i["sent"]], reminder_id)
        if hit:
            storage.save(REM, [i for i in items if i["id"] != hit["id"]])
    return "Reminder %d cancelled (%s - %s)." % (hit["id"], _at(hit), hit["text"]) if hit else (
        "FAILED - nothing was cancelled: no reminder with that number. Pending now:\n" + list_reminders())


def _meant(items, which):
    """The one with this number, or with these words when a small model gives those."""
    try:
        return next((i for i in items if i["id"] == int(which)), None)
    except (TypeError, ValueError):
        from . import manners
        want = manners.stems(which)
        hits = [i for i in items for has in [manners.stems(i["text"])] if want and has and (want <= has or has <= want)]
        return hits[0] if len(hits) == 1 else None


def add_task(text: str) -> str:
    """Add an item to his task list."""
    with storage.lock(TASKS):
        items = storage.load(TASKS, [])
        if any(not i.get("done") and i["text"].strip().lower() == text.strip().lower() for i in items):
            return "That stands on his task list already, so nothing was added. Tell him so."
        nid = max([i["id"] for i in items] + [0]) + 1
        items.append({"id": nid, "text": text.strip(), "done": False})
        storage.save(TASKS, items)
    what = text.strip().rstrip(".")
    return words.done("Task %d added." % nid, ["Yazdım efendim: %s." % what, "Görevlerinize ekledim efendim: %s." % what],
                      ["It's on your task list, sir: %s." % what, "Written down, sir: %s." % what])


def list_tasks() -> str:
    """List his open tasks with their numbers and his coming appointments: what the Tasks box of his window shows. Use for any question
    about his tasks or to-dos. Exams are not among them, name none."""
    from . import school                        # it asks this module for the tasks of the window
    out = ["%d: %s" % (i["id"], i["text"]) for i in open_tasks()] or ["No open tasks."]
    dates = ["%s: %s" % (e["title"], school.in_words(e["days"])) for e in school.upcoming(False)]
    return "\n".join(out + (["Appointments:"] + dates if dates else []))


def complete_task(task_id: int) -> str:
    """Mark a task as done by its number."""
    with storage.lock(TASKS):
        items = storage.load(TASKS, [])
        hit = _meant([i for i in items if not i.get("done")], task_id)
        if hit:
            hit["done"] = True
            storage.save(TASKS, items)
    return "Task %d done (%s)." % (hit["id"], hit["text"]) if hit else (
        "FAILED - nothing was marked: no open task with that number. On his list now: %s." % (
            "; ".join("%d: %s" % (i["id"], i["text"]) for i in open_tasks()) or "nothing"))


def open_tasks():
    return [i for i in storage.load(TASKS, []) if not i.get("done")]


def _is_due(item, now):
    try:
        return not item["sent"] and datetime.datetime.fromisoformat(item["when"]) <= now
    except Exception:
        return False                       # one broken entry must not block the others


def _turkish(item):
    """In which language did he ask for it?"""
    from .. import brain
    return item["tr"] if "tr" in item else brain.in_turkish(item.get("text") or "")


def _words(item):
    return "%s%s" % ("Hatırlatıyorum efendim: " if _turkish(item) else "Reminder, sir: ", item.get("text") or "...")


def _tick(ctx):
    """Send what is due. A reminder counts as sent only once WhatsApp took it; otherwise it is retried. One he wants to be called for is
    not written too (31 Dec: his phone rang and the message came with it): that comes only when he does not answer, see _ring."""
    from . import where
    due = [i for i in storage.load(REM, []) if _is_due(i, _now())]
    for i in [i for i in due if i.get("spot") and where.away_from(i["spot"])]:     # WhatsApp was away, and he has left the shop
        due.remove(i)
        _mark(i["id"], sent=True, over=True)
    done = {i["id"] for i in due if i.get("call") or ctx.notify(
        i.get("whole") or _words(i)) is not False}
    if done:
        with storage.lock(REM):
            items = storage.load(REM, [])
            for i in list(items):
                if i["id"] in done:
                    if i.get("repeat") and not i["sent"]:
                        again = {k: i[k] for k in ("text", "call", "tr", "repeat", "whole") if k in i}
                        items.append({"id": max(x["id"] for x in items) + 1, "sent": False, **again, "when": _next_time(i, _now())})
                    i["sent"], i["sent_at"] = True, time.time()
                    if i.get("call"):
                        i["told"] = False
            storage.save(REM, items)


_ringing = threading.Lock()
TROUBLE = 4                                             # tries that did not even ring, before what he wanted to hear is written


def _follow(now=None):
    """The reminders that were sent: does one of them have to ring?"""
    from . import phone
    now = now or time.time()
    for item in storage.load(REM, []):
        if not item.get("sent_at") or item.get("over"):
            continue
        what = phone.next_ring(item, now)
        if what == "over":
            _mark(item["id"], over=item.get("told", True) or _unanswered(item))
        elif what == "ring" and _ringing.acquire(blocking=False):
            threading.Thread(target=_ring, args=(item, now), daemon=True, name="ring").start()
            return                                      # one call at a time


def _mark(rid, **what):
    with storage.lock(REM):
        items = storage.load(REM, [])
        for i in items:
            if i["id"] == rid:
                i.update(what)
        storage.save(REM, items)


def _unanswered(item):
    """He was called and did not answer: now it is written. False: WhatsApp did not take it, try again."""
    from . import phone
    start = "Aradım ama açmadınız efendim: " if _turkish(item) else "I rang you, sir, but you did not answer: "
    return phone.tell(start, item["text"])


def _ring(item, now):
    from . import phone
    try:
        answered, why, rang = phone.ring(phone.words(item), "his reminder: %s" % item["text"].strip().rstrip("."))
        if not rang:                                    # they are talking right now, or something does not work: soon again
            trouble = item.get("failed", 0) + ("call already" not in why)
            told = item.get("told", True) or trouble >= TROUBLE and phone.tell(
                "I cannot phone you right now, sir (%s), so here it is: " % why[:80], item["text"])
            _mark(item["id"], failed_at=now, failed=trouble, told=told)
            return
        told = answered or item.get("told", not item.get("call")) or _unanswered(item)
        _mark(item["id"], rung=item.get("rung", 0) + 1, rang_at=now, over=answered, told=told)
    finally:
        _ringing.release()


def _loop(ctx):
    while True:
        try:
            _places()
            _tick(ctx)
            _follow()
        except Exception as e:
            log("reminders", "loop error:", e)
        time.sleep(15)


def start(ctx):
    threading.Thread(target=_loop, args=(ctx,), daemon=True, name="reminders").start()


_ABOUT_TASKS = re.compile(r"\b(?:tasks?|to-?dos?|to do list|g[öo]rev(?:im|ler\w*)?|yap[ıi]lacak\w*)\b", re.I)
AHEAD = [(lambda text: bool(_ABOUT_TASKS.search(text)), list_tasks)]      # 31 Dec: "what are my next tasks?" was answered with his exams
TOOLS = [set_reminder, remind_at, list_reminders, cancel_reminder, add_task, list_tasks, complete_task]
RULE = ("REMINDERS AND TASKS: set a reminder or add a task only when he clearly asks for one. When he says task, to-do or görev, it "
        "is add_task, whatever it is about, and when he says remind, a reminder. \"In N minutes\" is when=\"+N\"; "
        "otherwise work out the exact local date and time from the current time below. Say the day when it is not today. "
        "\"When I get home\" and the like is remind_at, not a guessed time.")


class _Promise:
    """"Yedide arıyorum", "I'll remind you": a promise that needs something set. "Uyanmazsanız ararım" and "shall I ..." are offers."""
    state = True                                # (asked "when will you ring me" he may say it from his notes)
    words = re.compile(r"\bI(?:'ll| will| am going to) remind you\b|\bhat[ıi]rlat(?:[ıi]r|aca[ğg]|[ıi]yor)[ıu]m\b|"
                       r"\b(?:ar[ıi]yorum|arar[ıi]m|arayaca[ğg][ıi]m|uyand[ıi]r(?:[ıi]r|aca[ğg])[ıi]m)\b", re.I)
    offer = re.compile(r"\?|\b\w+s[ae]n[ıi]z\b|\bif you\b|\bgerekirse\b|\bistersen\b|\w+m[ae]z\b|\bnot\b|n['’]t\b", re.I)

    def search(self, text):
        return any(self.words.search(s) and not self.offer.search(s) for s in sentences(text))


CLAIMS = [state(r"reminders?|remind", {"set_reminder", "remind_at", "cancel_reminder", "list_reminders"}),
          (_Promise(), {"set_reminder", "remind_at", "list_reminders", "need_to_buy", "bought", "shopping_list", "add_date", "web_search",
                        "do_in_browser", "nearest_shops", "pc_command", "search_mail", "search_news"}),
                                # (arıyorum: I am searching, too)
          (re.compile(r"\bI(?:'ll| will| am going to) (?:call|phone|ring|wake) you\b|"
                      r"\b(?:sizi|seni)\b[^.!?\n]{0,40}\b(?:arar|arayaca[ğg]|uyand[ıi]r(?:[ıi]r|aca[ğg]))[ıi]m\b", re.I),
           {"set_reminder", "remind_at", "list_reminders"}),
          state(r"tasks?|to-?dos?", {"add_task", "complete_task", "list_tasks"}),
          did(r"tasks?|to-?dos?|g[öo]rev\w*|yap[ıi]lacak\w*", {"add_task", "complete_task"}),
          did(r"reminders?|hat[ıi]rlat\w*|alarms?", {"set_reminder", "remind_at", "cancel_reminder"})]
READS = {"list_reminders"}
LIVE = live(r"\b(?:my|any|pending|open)\s+(?:reminders?|tasks?|to-?dos?)\b")
