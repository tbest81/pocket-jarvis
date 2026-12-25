"""Long-term memory: one fact per line in jarvis-data/memory.txt (the user can list and delete them)."""
import re

from . import storage

FILE = "memory.txt"
ASKED = re.compile(r"\b(?:remember|memor\w*|keep in mind|don'?t forget|note (?:that|this|down)|save|"
                   r"hat[ıi]rla\w*|unutma\w*|akl[ıi]nda|kaydet\w*|haf[ıi]za\w*|not (?:al|et)\w*)\b", re.I)
# true for a moment only: 25 Dec the list held "He is talking by voice on his laptop right now" and a long closed days before
PASSING = re.compile(r"\bright now\b|\bat the moment\b|\bby voice\b|\bUSDT\b|\bleverage\b|\b(?:stop[- ]loss|take[- ]profit)\b|"
                     r"\b(?:opened|holds?|closed)\b.*\b(?:long|short|position)\b", re.I)


def lines():
    return [l for l in storage.read_text(FILE).splitlines() if l.strip()]


def add(fact):
    fact = " ".join((fact or "").split())
    if fact:
        with storage.lock(FILE):
            if fact.lower() not in (l.strip().lower() for l in lines()):   # no duplicates
                storage.append_line(FILE, fact)


def remove(number):
    """Delete fact number (1-based). Returns the removed text or None."""
    with storage.lock(FILE):
        items = lines()
        if not 1 <= number <= len(items):
            return None
        removed = items.pop(number - 1)
        storage.write_text(FILE, "\n".join(items) + ("\n" if items else ""))
        return removed


def clear():
    with storage.lock(FILE):
        storage.write_text(FILE, "")


def save_memory(fact: str) -> str:
    """Save a lasting fact about the user or a lasting preference to long-term memory. Call this only when
    the user explicitly asks you to remember something. fact: one short clear sentence."""
    from . import brain
    if not ASKED.search(brain.CURRENT.get("text", "") or ""):
        return "NOT SAVED: he did not ask for it in this message. If it matters, he can write: remember: <the fact>"
    add(fact)
    return "Saved."


TOOLS = [save_memory]
