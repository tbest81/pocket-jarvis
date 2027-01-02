"""What makes the laptop window and WhatsApp one and the same Jarvis (29 Dec): commands carried out here without the server
(music, sites) are told to it, so they are in the shared memory; the window shows what was said on WhatsApp and the alerts
that came while it was closed; and a file or picture can be given to him here too (dropped on the window or pasted)."""
import base64
import mimetypes
import os
import re
import threading
import time

from common import STATE, TO_SAY, bubble, log, recent
from server_link import server_call

SMALL = re.compile(r"^(?:Volume|Next track|Previous track|Already)")       # not worth a place in the memory
MAX_FILE = 18 * 1024 * 1024


def note(command, reply):
    """Puts a command that was carried out here into the shared memory; gives the reply back."""
    log("local:", reply)
    if not SMALL.match(str(reply)):
        threading.Thread(target=_note, args=(command, str(reply)), daemon=True).start()
    return reply


def _note(command, reply):
    try:
        server_call("/note", {"user": command, "reply": reply, "via": "pc"}, timeout=20)
    except Exception as e:                       # music must work without the server too
        log("not noted on the server:", str(e)[:100])


# ---------------------------------------------------------------- the end of a job, or its question (server/jarvis/skills/errand.py)
def tell(text, aloud, asks):
    recent("Jarvis: " + text)
    bubble(text)
    log("told:", text)
    if aloud:
        TO_SAY.append((text, asks))                          # the voice loop says it, so that he does not hear himself call


def speak_up(say, seconds):
    """Says what is waiting. Only after a question he listens without a new call: at the end of a job a video may well be playing."""
    text, asks = TO_SAY.pop(0)
    say(text)
    STATE.update(asked=asks, follow=asks and STATE["listening"], follow_min=3, follow_until=time.time() + 2 * seconds, ui="idle")


def on_the_phone():
    """Is he talking to Jarvis on the phone right now? "Yes, Jarvis" into it woke the one on the laptop too (1 Jan). The window asks the
    server every second and notes it; a few seconds later it is over."""
    return time.time() - STATE.get("on_call", 0) < 4


# ---------------------------------------------------------------- what was said and told elsewhere
def when(t):
    day = "%H:%M" if time.localtime(t)[:3] == time.localtime()[:3] else "%d.%m %H:%M"
    return time.strftime(day, time.localtime(t))


def show(chat, notices, data, seen):
    """New lines from the server for the window. chat and notices are its two lists, seen is kept between two calls.
    The first time everything is shown; later only what was said on WhatsApp, the rest is there already."""
    if not data:
        return
    rows, empty = data.get("talk") or [], "talk" not in seen and not len(chat.items)
    for r in rows:
        via = str(r.get("via") or "")
        if r["t"] <= seen.get("talk", 0) or via.startswith("pc") and not empty:
            continue
        chat.push(("You (WhatsApp): " if via.startswith("wa") else "You: ") + r["u"], when(r["t"]))
        chat.push("Jarvis: " + r["a"].replace("*", ""), when(r["t"]))
    if data.get("talk") is not None:
        seen["talk"] = max([seen.get("talk", 0)] + [r["t"] for r in rows])
    back = data.get("welcome") or {}
    if back.get("t", 0) > seen.get("welcome", 0) and back.get("text"):          # he has sat down again: on the screen, without a sound
        seen["welcome"] = back["t"]
        chat.push("Jarvis: " + str(back["text"]).replace("*", ""), when(time.time()))
    for t, text in data.get("alerts") or []:
        text = " ".join(text.split())[:300]
        if t <= seen.get("alerts", 0) or time.time() - t < 20:      # a fresh one is on its way by itself
            continue
        seen["alerts"] = t
        if not any(line.endswith(text) for line in notices.items):
            notices.push(text, when(t))


# ---------------------------------------------------------------- files and pictures
def grab(mime):
    """(name, bytes) of a file or picture that was dropped or copied, None if it is only text."""
    for url in mime.urls() if mime.hasUrls() else ():
        path = url.toLocalFile()
        if path and os.path.isfile(path):
            if os.path.getsize(path) > MAX_FILE:
                return os.path.basename(path), None
            with open(path, "rb") as f:
                return os.path.basename(path), f.read()
    if mime.hasImage() and not (mime.hasText() and mime.text().strip()):
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice
        data = QByteArray()
        buf = QBuffer(data)
        buf.open(QIODevice.WriteOnly)
        mime.imageData().save(buf, "PNG")
        return "picture.png", bytes(data)
    return None


def give(name, data, question):
    """Sends the file with his question, the same way WhatsApp does; the answer comes into the window."""
    threading.Thread(target=_give, args=(name, data, question), daemon=True).start()


def _give(name, data, question):
    STATE["busy"], STATE["ui"] = True, "thinking"
    try:
        kind = mimetypes.guess_type(name)[0] or ("image/webp" if name.lower().endswith(".webp") else "")
        reply = server_call("/doc", {"data_b64": base64.b64encode(data).decode("ascii"), "mime": kind, "name": name,
                                     "caption": question, "via": "pc"}, timeout=180)["reply"]
    except Exception as e:
        log("file not read:", str(e)[:150])
        reply = "I could not read that file, sir."
    reply = reply.replace("*", "").replace("#", "").strip()
    log("file:", name, "->", reply[:120])
    recent("Jarvis: " + reply)
    bubble(reply)
    STATE["busy"], STATE["ui"] = False, "idle"
