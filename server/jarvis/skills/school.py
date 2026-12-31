"""Exams, deadlines and appointments: saved dates, countdowns, reminders 7/1/0 days before, HUD cards."""
import re
import threading
import time
from datetime import date, datetime, timedelta

from .. import config, storage
from ..claims import claim
from ..log import log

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
        return "That date is not valid. Use the format YYYY-MM-DD."
    title = title.strip()[:120]
    if not title:
        return "I need a title."
    with _lock:
        items = [i for i in _items() if i.get("title", "").lower() != title.lower()]
        items.append({"title": title, "date": d.isoformat(), "note": note.strip()[:200]})
        items.sort(key=lambda i: i.get("date", ""))
        storage.save(FILE, items)
    return "Saved: %s on %s (%s)." % (title, _fmt(d), _when((d - _today()).days))


def remove_date(title: str) -> str:
    """Remove a saved exam, deadline or appointment by (part of) its title. Use only when the user asks to remove one."""
    q = title.strip().lower()
    if not q:
        return "I need part of the title."
    with _lock:
        items = _items()
        hits = [i for i in items if q in i.get("title", "").lower()]
        if not hits:
            return "I found no saved date matching that."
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
    d = date.fromisoformat(item["date"])
    extra = (" Note: " + item["note"]) if item.get("note") else ""
    if n == 0:
        return "Today, sir: %s.%s" % (item["title"], extra)
    if n == 1:
        return "Tomorrow, sir: %s (%s).%s" % (item["title"], _fmt(d), extra)
    return "Heads up, sir: %s is in %d days (%s).%s" % (item["title"], n, _fmt(d), extra)


def _loop(ctx):
    time.sleep(150)
    while True:
        try:
            now = datetime.now(TZ)
            if (now.hour, now.minute) >= (8, 30):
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
                        if n in OFFSETS and key not in sent:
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
def _is_exam(title):
    return "exam" in (title or "").lower()


def _target_ts(item):
    """Epoch seconds of an entry's date + time (HH:MM in time/note/title, default 09:00)."""
    hh, mm = 9, 0
    for field in ("time", "note", "title"):
        m = re.search(r"\b([01]?\d|2[0-3])[:.]([0-5]\d)\b", str(item.get(field, "") or ""))
        if m:
            hh, mm = int(m.group(1)), int(m.group(2))
            break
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
            out.append({"title": i.get("title", "-"), "days": n, "ts": _target_ts(i)})
    return out


def _status_exams():
    return [{"name": e["title"], "days": e["days"], "ts": e["ts"]} for e in upcoming(True)] or None


TOOLS = [add_date, remove_date, upcoming_dates]
def _status_tasks():
    """HUD Tasks card: open tasks first, then upcoming appointments (non-exam dates)."""
    from . import reminders
    out = [{"text": t["text"], "done": False} for t in reminders.open_tasks()]
    out += [{"text": e["title"], "done": False, "ts": e["ts"]} for e in upcoming(False)]
    return out or None


STATUS = {"exams": _status_exams, "tasks": _status_tasks}
_DATES = re.compile(r"\b(?:exams?|mid-?terms?|finals?|deadlines?|appointments?|s[ıi]nav\w*|vize\w*|randevu\w*)\b", re.I)
AHEAD = [(lambda text: bool(_DATES.search(text)), upcoming_dates)]        # 31 Dec: "when is my next exam?" took six seconds
CLAIMS = [claim(r"exams?|deadlines?|appointments?|dates?", {"add_date", "remove_date", "upcoming_dates"})]
