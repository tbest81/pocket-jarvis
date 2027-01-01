"""Reminders (sent on WhatsApp at the right time, or when he comes to a place or leaves it, and followed by a call when he asked for one
or has not seen it) and a simple task list."""
import datetime
import re
import threading
import time

from .. import config, storage
from ..claims import claim, live
from ..log import log

REM, TASKS = "reminders.json", "tasks.json"


def _now():
    return datetime.datetime.now(config.TZ)


def set_reminder(when: str, text: str, call: bool = False) -> str:
    """Schedule a reminder. when: "+N" for "in N minutes" (in an hour: "+60"), otherwise the local date and time YYYY-MM-DDTHH:MM (work
    it out from the current local time in the prompt). text: what to remind him about, in his language. call: true only when he wants to be
    called, phoned or woken up at that time; then his phone rings."""
    now, when = _now(), str(when).strip()
    try:
        dt = now + datetime.timedelta(minutes=float(when[1:])) if when[:1] == "+" else datetime.datetime.fromisoformat(when)
    except (ValueError, OverflowError):
        return "Error: use +N for in N minutes, or the format YYYY-MM-DDTHH:MM."
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=config.TZ)
    wrong = _not_what_he_said(dt, now)
    if wrong:
        return wrong
    if dt <= now - datetime.timedelta(minutes=2):
        return "FAILED - not set: that time is in the past. Do not take another day by yourself: ask him when he wants it."
    dt = max(dt, now)                           # "in a minute", said at 21:27:55, was 21:28 and over before it was set
    nid = _add({"when": dt.isoformat(), "text": text.strip(), **({"call": True} if call else {})})
    days = (dt.astimezone(config.TZ).date() - now.date()).days
    return "Reminder %d set for %s (%s, %s from now).%s" % (
        nid, dt.strftime("%Y-%m-%d %H:%M"), {0: "today", 1: "TOMORROW, say so"}.get(days, dt.strftime("%A")),
        _how_long((dt - now).total_seconds()), " His phone will ring then." if call else "")


_ONES = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
         "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "bi": 1, "bir": 1, "iki": 2, "üç": 3, "dört": 4, "beş": 5,
         "altı": 6, "yedi": 7, "sekiz": 8, "dokuz": 9, "on": 10, "yirmi": 20, "otuz": 30, "kırk": 40, "elli": 50}
_N = r"(\d+(?:[.,]\d+)?|%s)" % "|".join(_ONES)
_IN = re.compile(r"\bin (?:about |like )?%s ?(min|hour|hr)\w*|"
                 r"\b%s ?(dk|dakika|saat|sa)(?: ?(?:sonra|i[çc]inde)|['’]?ya\b)" % (_N, _N), re.I)
_HALF = re.compile(r"\bin half an hour\b|\byar[ıi]m saat (?:sonra|i[çc]inde)", re.I)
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
    nid = _add({"place": name, "leaving": bool(leaving), "set": time.time(), "text": text.strip(), **({"call": True} if call else {})})
    return "Reminder %d set for when he %s %s%s.%s" % (
        nid, "leaves" if leaving else "gets to", name,
        " the next time; he is there now" if not leaving and st["at"]["name"] == name else "", " His phone will ring then." if call else "")


def _add(item):
    with storage.lock(REM):
        items = storage.load(REM, [])
        nid = max([i["id"] for i in items] + [0]) + 1
        items.append({"id": nid, "sent": False, **item})
        storage.save(REM, items)
    return nid


def say_now(text, whole, wait, spot):
    """A reminder Jarvis thought of himself. whole: the message. He is called when he has not seen it after so many seconds, as long as he
    is still at that spot."""
    return _add({"when": _now().isoformat(), "text": text, "whole": whole, "wait": wait, "spot": spot})


def _at(i):
    return i["when"][:16].replace("T", " ") if "when" in i else "when he %s %s" % ("leaves" if i.get("leaving") else "gets to", i["place"])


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
    rid = int(reminder_id)
    with storage.lock(REM):
        items = storage.load(REM, [])
        keep = [i for i in items if i["id"] != rid]
        storage.save(REM, keep)
    return "Reminder %d cancelled." % rid if len(keep) != len(items) else "No reminder with that number."


def add_task(text: str) -> str:
    """Add an item to his task list."""
    with storage.lock(TASKS):
        items = storage.load(TASKS, [])
        nid = max([i["id"] for i in items] + [0]) + 1
        items.append({"id": nid, "text": text.strip(), "done": False})
        storage.save(TASKS, items)
    return "Task %d added." % nid


def list_tasks() -> str:
    """List his open tasks with their numbers and his coming appointments: what the Tasks box of his window shows. Use for any question
    about his tasks or to-dos. Exams are not among them, name none."""
    from . import school                        # it asks this module for the tasks of the window
    out = ["%d: %s" % (i["id"], i["text"]) for i in open_tasks()] or ["No open tasks."]
    dates = ["%s: %s" % (e["title"], school.in_words(e["days"])) for e in school.upcoming(False)]
    return "\n".join(out + (["Appointments:"] + dates if dates else []))


def complete_task(task_id: int) -> str:
    """Mark a task as done by its number."""
    tid = int(task_id)
    with storage.lock(TASKS):
        items = storage.load(TASKS, [])
        hit = [i for i in items if i["id"] == tid]
        for i in hit:
            i["done"] = True
        storage.save(TASKS, items)
    return "Task %d done." % tid if hit else "No task with that number."


def open_tasks():
    return [i for i in storage.load(TASKS, []) if not i.get("done")]


def _is_due(item, now):
    try:
        return not item["sent"] and datetime.datetime.fromisoformat(item["when"]) <= now
    except Exception:
        return False                       # one broken entry must not block the others


def _tick(ctx):
    """Send what is due. A reminder counts as sent only once WhatsApp took it; otherwise it is retried. One he wants to be called for is
    not written too (31 Dec: his phone rang and the message came with it): that comes only when he does not answer, see _ring."""
    due = [i for i in storage.load(REM, []) if _is_due(i, _now())]
    done = {i["id"] for i in due if i.get("call") or ctx.notify(
        i.get("whole") or "Reminder, sir: " + i["text"]) is not False}
    if done:
        with storage.lock(REM):
            items = storage.load(REM, [])
            for i in items:
                if i["id"] in done:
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
    from .. import brain
    from . import phone
    start = "Aradım ama açmadınız efendim: " if brain.in_turkish(item["text"]) else "I rang you, sir, but you did not answer: "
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
RULE = ("REMINDERS AND TASKS: set a reminder or add a task only when he clearly asks for one. \"In N minutes\" is when=\"+N\"; "
        "otherwise work out the exact local date and time from the current time below. Say the day when it is not today. "
        "\"When I get home\" and the like is remind_at, not a guessed time.")
CLAIMS = [claim(r"reminders?|remind", {"set_reminder", "remind_at", "cancel_reminder", "list_reminders"}),
          (re.compile(r"\bI(?:'ll| will| am going to) (?:call|phone|ring|wake) you\b|"
                      r"\b(?:sizi|seni)\b[^.!?\n]{0,40}\b(?:arar|arayaca[ğg]|uyand[ıi]r(?:[ıi]r|aca[ğg]))[ıi]m\b", re.I),
           {"set_reminder", "remind_at", "list_reminders"}),
          claim(r"tasks?|to-?dos?", {"add_task", "complete_task", "list_tasks"})]
LIVE = live(r"\b(?:my|any|pending|open)\s+(?:reminders?|tasks?|to-?dos?)\b")
