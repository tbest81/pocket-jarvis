"""Exams, deadlines and appointments: saved dates, countdowns, reminders 7/1/0 days before, HUD cards."""
import re
import threading
import time
from datetime import date, datetime, timedelta

from .. import config, storage
from ..claims import did, state
from ..log import log
from . import reminders

TZ = config.TZ
FILE, SENT = "school_dates.json", "school_sent.json"
OFFSETS = (7, 1, 0)
_lock = threading.Lock()


def _today():
    return datetime.now(TZ).date()


def _items():
    return storage.load(FILE, [])


def _when(n):
    if n == 0:
        return "today"
    if n == 1:
        return "tomorrow"
    if n > 1:
        return "in %d days" % n
    return "%d days ago" % -n


def _fmt(d):
    return d.strftime("%a %d %b %Y")


def in_words(days):
    """"Mon 01 Feb 2027 (in 32 days)"."""
    return "%s (%s)" % (_fmt(_today() + timedelta(days)), _when(days))


def add_date(title: str, date_iso: str, note: str = "") -> str:
    """Save or update an exam, deadline or appointment. date_iso is YYYY-MM-DD in the user's local calendar;
    work out the year from the current local time. Use only when the user asks to add, save or change such a
    date. Put a time or place in note if the user gave one."""
    try:
        d = date.fromisoformat(date_iso.strip())
    except Exception:
        return "FAILED - that date is not valid. Use the format YYYY-MM-DD."
    if reminders.a_day_late(d, datetime.now(config.TZ)):
        d -= timedelta(days=1)
    title = title.strip()[:120]
    if not title:
        return "I need a title."
    if d < _today() - timedelta(days=1):
        return "FAILED - not saved: %s is past (today is %s). Look at the year, or ask him for the day." % (_fmt(d), _fmt(_today()))
    with _lock:
        near = [i for i in _items() if i.get("title", "").lower() != title.lower() and _same_exam(i, title, d)]
        twin = next((i for i in near if i["date"] == d.isoformat()), None)          # "Kimya sınavı" on the day of "Chemistry mid-term 2"
        if twin:
            title, note = twin["title"], note.strip() or twin.get("note", "")
        items = [i for i in _items() if i.get("title", "").lower() != title.lower()]
        items.append({"title": title, "date": d.isoformat(), "note": note.strip()[:200]})
        items.sort(key=lambda i: i.get("date", ""))
        storage.save(FILE, items)
    also = "" if twin or not near else (" %s on %s stands there too and stays, unless he said that it was moved." % (
        near[0]["title"], _fmt(date.fromisoformat(near[0]["date"]))))
    return "Saved: %s on %s (%s).%s" % (title, _fmt(d), _when((d - _today()).days), also)


def _same_exam(item, title, day):
    """Another exam of the same course within a week of that day."""
    try:
        apart = abs((date.fromisoformat(item["date"]) - day).days)
    except (KeyError, ValueError):
        return False
    return apart <= 7 and _is_exam(title) and _is_exam(item.get("title")) and bool(subjects(title) & subjects(item.get("title")))


def remove_date(title: str) -> str:
    """Remove a saved exam, deadline or appointment by (part of) its title. Use only when the user asks to remove one."""
    q = title.strip().lower()
    if not q:
        return "I need part of the title."
    with _lock:
        items = _items()
        hits = [i for i in items if q in i.get("title", "").lower()] or [
            i for i in items if subjects(q) & subjects(i.get("title")) and _is_exam(i.get("title"))]
        if not hits:
            return "FAILED - I found no saved date matching that."
        hits = [i for i in hits if q == i.get("title", "").lower()] or hits
        if len(hits) > 1:
            return "More than one match: " + "; ".join(i["title"] for i in hits) + ". Which one?"
        items.remove(hits[0])
        storage.save(FILE, items)
    return "Removed: %s." % hits[0]["title"]


def upcoming_dates(days: int = 180) -> str:
    """List the user's saved exams, deadlines and appointments with the exact number of days left. Use for any
    question about exams, deadlines, appointments or countdowns, and in the morning briefing."""
    try:
        days = max(1, min(int(days), 730))
    except Exception:
        days = 180
    today = _today()
    with _lock:
        items = _items()
    lines = []
    for i in sorted(items, key=lambda x: x.get("date", "")):
        try:
            d = date.fromisoformat(i["date"])
        except Exception:
            continue
        n = (d - today).days
        if 0 <= n <= days:
            extra = (" - " + i["note"]) if i.get("note") else ""
            lines.append("%s: %s (%s)%s" % (i["title"], _fmt(d), _when(n), extra))
    if not lines:
        return "No saved exams or appointments in the next %d days." % days
    return "\n".join(lines)


def _message(item, n):
    from .. import words
    from . import manners
    d, tr, what, note = date.fromisoformat(item["date"]), manners.in_turkish(), item["title"], item.get("note")
    extra = " (%s)" % note if note else ""
    if n <= 1:
        day = (("Bugün", "Yarın") if tr else ("Today", "Tomorrow"))[n]
        wish = (" Başarılar efendim." if tr else " Good luck, sir.") if not n and _is_exam(what) else ""
        return ("%s: %s%s%s.%s" % (day, what, extra, "" if wish else " efendim", wish)) if tr else (
            "%s%s: %s%s.%s" % (day, "" if wish else ", sir", what, extra, wish))
    day = "%d %s %s" % (d.day, words.MONTHS_TR[d.month - 1], words.DAYS_TR[d.weekday()]) if tr else _fmt(d)
    return ("%s: %d gün kaldı efendim, %s%s." if tr else "%s is in %d days, sir, on %s%s.") % (what, n, day, extra)


def _due(item, n, now):
    """At half past eight, or when he is up; what is in the morning of today two hours before it, he shall not hear of it on the way."""
    from . import manners
    at, clock = _hour(item), (now.hour, now.minute)
    if n and clock < (12, 30) and manners.is_up(now.timestamp()) is False:
        return False                            # "in seven days" does not have to wake him
    first = (8, 30) if n or not at or at >= (11, 0) else (max(6, at[0] - 2), at[1] if at[0] >= 8 else 30)
    return clock >= first


def over(e, now=None):
    """Is an exam or appointment of today behind him? Only where its hour is known."""
    return bool(e.get("timed")) and e["days"] == 0 and e["ts"] + 2 * 3600 < (now or time.time())


def _loop(ctx):
    time.sleep(150)
    while True:
        try:
            now = datetime.now(TZ)
            if now.hour >= 6:
                today = now.date()
                with _lock:
                    items = _items()
                    sent = storage.load(SENT, {})
                    changed = False
                    for i in items:
                        try:
                            n = (date.fromisoformat(i["date"]) - today).days
                        except Exception:
                            continue
                        key = "%s|%s|%d" % (i["title"], i["date"], n)
                        if n in OFFSETS and key not in sent and _due(i, n, now):
                            if ctx.notify(_message(i, n)) is False:
                                continue                      # WhatsApp is down: again on the next round
                            sent[key] = today.isoformat()
                            changed = True
                    if changed:
                        storage.save(SENT, sent)
        except Exception as e:
            log("school", "loop error:", e)
        time.sleep(900)


def start(ctx):
    threading.Thread(target=_loop, args=(ctx,), daemon=True, name="school").start()


# ---------------------------------------------------------------- HUD cards
_EXAM = re.compile(r"\bexam(?:s|en|ination\w*)?\b|\besam[ei]\b|\bparziale\b|\bmid[- ]?terms?\b|s[ıi]nav|\bvize\w*|"
                   r"\bquiz\b|\bfinals?\b|\bfinal[iı]\b", re.I)
_NO_EXAM = re.compile(r"randevu|ba[şs]vuru|konsolos|visa|appointment|league|\bcup\b|kupa|ma[çc]\b|match|lig\w*",
        re.I)       # a visa is no mid-term
SUBJECTS = {"math": r"\bmath|\bmatem|analiz|analys|analis|calcul|cebir|algebra|geomet", "chemistry": r"chem|kimya|chimi",
        "physics": r"phys|fizik|fisic",
            "computer": r"comput|bilgisayar|python|programl|programm|informat|yaz[ıi]l[ıi]m|\bcs\b"}


# nothing but the name of a course ("Chemistry", "Math written, 2nd try", "Analiz 1 yazılı"): on a list of dates that is its exam
_COURSE = re.compile(
    r"^\W*(?:(?:chem\w*|kimya\w*|chimica|phys\w*|fizik|fisica|math\w*|matem\w*|anal[iy]\w*|calculus|cebir|linear|lineer|algebra|"
    r"geometr\w*|computer|comp|sciences?|cs|bilgisayar|bilimi?|python|programming|programlama|informati\w*|final\w*|"
    r"written|oral|scritto|orale|pc|test\w*|yaz[ıi]l[ıi]\w*|s[öo]zl[üu]\w*|theory|teori|coding|code|part|try|call|appello|"
    r"first|second|third|1st|2nd|3rd|birinci|ikinci|and|ve|the|of|i{1,3}|[1-4])\b\W*)+$", re.I)


def _is_exam(title):
    """"Kimya sınavı" and "Chemistry mid-term 2" are exams too (until 2 Jan only what had "exam" in its name stood in the box)."""
    title = title or ""
    if _NO_EXAM.search(title):
        return False
    return bool(_EXAM.search(title) or subjects(title) and _COURSE.match(title))


def subjects(text):
    """{"chemistry"} for "kimya", "Chemistry mid-term 2" and "chimica"."""
    return {k for k, rx in SUBJECTS.items() if re.search(rx, text or "", re.I)}


def _hour(item):
    """(hour, minute) when it is known, else None."""
    for field in ("time", "note", "title"):
        m = re.search(r"\b([01]?\d|2[0-3])[:.]([0-5]\d)\b", str(item.get(field, "") or ""))
        if m:
            return int(m.group(1)), int(m.group(2))
    return None


def _target_ts(item):
    """Epoch seconds of an entry's date + time (HH:MM in time/note/title, default 09:00)."""
    hh, mm = _hour(item) or (9, 0)
    try:
        d = date.fromisoformat(item["date"])
        return int(datetime(d.year, d.month, d.day, hh, mm, tzinfo=TZ).timestamp())
    except Exception:
        return None


def upcoming(exams):
    """Future entries, sorted: exams if exams=True, everything else (appointments) otherwise."""
    today, out = _today(), []
    for i in sorted(_items(), key=lambda x: x.get("date", "")):
        if _is_exam(i.get("title")) != exams:
            continue
        try:
            n = (date.fromisoformat(i["date"]) - today).days
        except Exception:
            continue
        if n >= 0:
            out.append({"title": i.get("title", "-"), "days": n, "ts": _target_ts(i), "timed": bool(_hour(i))})
    return out


def is_behind_him(text):
    """True when the exams of this subject are all over: one is among his dates, and none of them is still to come."""
    mine, left = subjects(text), [e["title"] for e in upcoming(True)]
    had = [i.get("title") or "" for i in _items() if _is_exam(i.get("title")) and mine & subjects(i.get("title"))]
    return bool(had) and not any(mine & subjects(x) for x in left)


def _status_exams():
    return [{"name": e["title"], "days": e["days"], "ts": e["ts"]} for e in upcoming(True)] or None


TOOLS = [add_date, remove_date, upcoming_dates]


def _status_tasks():
    """HUD Tasks card: open tasks first, then upcoming appointments (non-exam dates)."""
    out = [{"text": t["text"], "done": False} for t in reminders.open_tasks()]
    out += [{"text": e["title"], "done": False, "ts": e["ts"]} for e in upcoming(False)]
    return out or None


STATUS = {"exams": _status_exams, "tasks": _status_tasks}
_DATES = re.compile(r"\b(?:exams?|mid-?terms?|finals?|deadlines?|appointments?|s[ıi]nav\w*|vize\w*|randevu\w*)\b", re.I)
AHEAD = [(lambda text: bool(_DATES.search(text)), upcoming_dates)]        # 31 Dec: "when is my next exam?" took six seconds
CLAIMS = [state(r"exams?|deadlines?|appointments?|dates?", {"add_date", "remove_date", "upcoming_dates"}),
          did(r"exams?|deadlines?|appointments?|s[ıi]nav\w*|randevu\w*|takvim\w*", {"add_date", "remove_date"})]
