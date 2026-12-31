"""Reminders (sent on WhatsApp at the right time) and a simple task list."""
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


def set_reminder(when: str, text: str) -> str:
    """Schedule a reminder. when: local date and time YYYY-MM-DDTHH:MM (work it out from the current local
    time in the prompt). text: what to remind him about."""
    try:
        dt = datetime.datetime.fromisoformat(when.strip())
    except ValueError:
        return "Error: use the format YYYY-MM-DDTHH:MM."
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=config.TZ)
    if dt <= _now():
        return "Error: that time is in the past. Ask him for a future time."
    with storage.lock(REM):
        items = storage.load(REM, [])
        nid = max([i["id"] for i in items] + [0]) + 1
        items.append({"id": nid, "when": dt.isoformat(), "text": text.strip(), "sent": False})
        storage.save(REM, items)
    return "Reminder %d set for %s." % (nid, dt.strftime("%Y-%m-%d %H:%M"))


def list_reminders() -> str:
    """List his pending reminders with their numbers."""
    items = [i for i in storage.load(REM, []) if not i["sent"]]
    if not items:
        return "No pending reminders."
    return "\n".join("%d: %s - %s" % (i["id"], i["when"][:16].replace("T", " "), i["text"]) for i in items)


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
    """Send what is due. A reminder counts as sent only once WhatsApp took it; otherwise it is retried."""
    due = [i for i in storage.load(REM, []) if _is_due(i, _now())]
    done = {i["id"] for i in due if ctx.notify("Reminder, sir: " + i["text"]) is not False}
    if done:
        with storage.lock(REM):
            items = storage.load(REM, [])
            for i in items:
                if i["id"] in done:
                    i["sent"] = True
            storage.save(REM, items)


def _loop(ctx):
    while True:
        try:
            _tick(ctx)
        except Exception as e:
            log("reminders", "loop error:", e)
        time.sleep(15)


def start(ctx):
    threading.Thread(target=_loop, args=(ctx,), daemon=True, name="reminders").start()


_ABOUT_TASKS = re.compile(r"\b(?:tasks?|to-?dos?|to do list|g[öo]rev(?:im|ler\w*)?|yap[ıi]lacak\w*)\b", re.I)
AHEAD = [(lambda text: bool(_ABOUT_TASKS.search(text)), list_tasks)]      # 31 Dec: "what are my next tasks?" was answered with his exams
TOOLS = [set_reminder, list_reminders, cancel_reminder, add_task, list_tasks, complete_task]
RULE = ("REMINDERS AND TASKS: set a reminder or add a task only when he clearly asks for one. Work out the exact "
        "local date and time from the current time below.")
CLAIMS = [claim(r"reminders?|remind", {"set_reminder", "cancel_reminder", "list_reminders"}),
          claim(r"tasks?|to-?dos?", {"add_task", "complete_task", "list_tasks"})]
LIVE = live(r"\b(?:my|any|pending|open)\s+(?:reminders?|tasks?|to-?dos?)\b")
