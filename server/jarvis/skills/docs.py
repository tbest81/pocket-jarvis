"""Documents he sends (PDF, image, text): stored, summarized, and attached to his next questions for one hour.
"Send this to my PC" (as the caption, or as his next message) puts the file - any type - into the laptop's
Downloads folder directly, without the model reading or summarizing it."""
import base64
import os
import re
import time

from .. import config, llm, storage

DOCS_DIR = config.data_path("docs")
INFO = "current_doc.json"
LAST = "last_file.json"      # the last file he sent, any type, for "send this to my PC"
MAX_TO_PC = 30 * 1024 * 1024    # must reach the laptop within the bridge's 120 s wait
TO_PC = re.compile(
    r"\b(?:send|save|put|move|transfer|download)\b.{0,40}?\b(?:to|on|onto)\s+(?:my\s+|the\s+)?"
    r"(?:pc|laptop|computer|desktop)\b"
    r"|\b(?:pc|bilgisayar|laptop)\w*\W{0,2}(?:ye|ya|e|a)?\s*(?:g[öo]nder|kaydet|at|yolla|indir)", re.I)
TYPES = ("application/pdf", "image/png", "image/jpeg", "image/webp", "text/plain")
IDLE_CLOSE = 3600            # the document stops being attached 1 h after its last use
os.makedirs(DOCS_DIR, exist_ok=True)


def current_doc_part():
    info = storage.load(INFO, None)
    if not info or not os.path.exists(info.get("path", "")):
        return None
    if time.time() - info.get("t", 0) > IDLE_CLOSE:
        close()
        return None
    info["t"] = time.time()
    storage.save(INFO, info)
    with open(info["path"], "rb") as f:
        return llm.types.Part.from_bytes(data=f.read(), mime_type=info["mime"])


def current_doc_name():
    info = storage.load(INFO, None)
    return os.path.splitext(info.get("name", ""))[0] if info else ""


def close():
    try:
        os.remove(config.data_path(INFO))
    except FileNotFoundError:
        pass


def _route_doc(req):
    """A file from WhatsApp or from the laptop window (via "pc"); whatever answers it, the exchange is remembered."""
    from .. import brain
    d = _answer(req)
    if not d.pop("kept", False):
        brain.note("(document: %s) %s" % (req.get("name") or "file", (req.get("caption") or "").strip()), d["reply"], req.get("via"))
    return d


def _answer(req):
    from .. import brain
    from .pc import save_to_pc
    mime = (req.get("mime") or "").split(";")[0]
    name = req.get("name") or "file"
    caption = (req.get("caption") or "").strip()
    data = base64.b64decode(req.get("data_b64", ""))
    kept = None
    if len(data) <= MAX_TO_PC:                              # remember any file, for "send this to my PC"
        kept = _keep(name, data)
        storage.save(LAST, {"path": kept, "name": name, "t": time.time()})
    if TO_PC.search(caption):
        if len(data) > MAX_TO_PC:
            return {"reply": "That file is bigger than 30 MB, sir; I cannot move it to the PC."}
        return {"reply": save_to_pc(name, data)}
    if mime not in TYPES:
        return {"reply": "I can read PDF, PNG, JPG, WEBP and TXT files, sir. Export slides or Word files as PDF "
                         "first. This one is: " + (mime or "unknown")}
    if len(data) > 18 * 1024 * 1024:
        return {"reply": "That file is bigger than 18 MB, sir. Split it or send fewer pages."}
    path = kept or _keep(name, data)
    storage.save(INFO, {"path": path, "mime": mime, "name": name, "t": time.time()})
    from . import quiz
    for pattern, handler in quiz.START:                     # "quiz me" as the caption: start the quiz right away
        m = pattern.search(caption)
        if m:
            reply = handler(caption, m)
            if reply:
                return {"reply": reply}
    from . import copytrade
    if mime in copytrade.IMAGES and copytrade.CAPTION.search(caption):   # "trade" as a photo's caption
        return {"reply": copytrade._cmd_photo(caption, None)}
    task = caption or "Summarize this document in a clear structure and list the key concepts I should know."
    return {"reply": brain.ask("(document: %s) %s" % (name, task), via=req.get("via")), "kept": True}


def _keep(name, data):
    path = os.path.join(DOCS_DIR, "%d_%s" % (time.time() * 1000, re.sub(r"[^A-Za-z0-9._-]", "_", name)[:80]))
    with open(path, "wb") as f:
        f.write(data)
    for old in os.listdir(DOCS_DIR):                       # keep two weeks of documents
        p = os.path.join(DOCS_DIR, old)
        if p != path and time.time() - os.path.getmtime(p) > 14 * 86400:
            os.remove(p)
    return path


def _cmd_to_pc(text, m):
    """His message is only "send this to my PC" (no file attached): the last file he sent, within an hour."""
    from .pc import save_to_pc
    last = storage.load(LAST, None)
    if not last or time.time() - last.get("t", 0) > IDLE_CLOSE or not os.path.exists(last.get("path", "")):
        return None                                        # nothing recent: an ordinary message for the model
    with open(last["path"], "rb") as f:
        return save_to_pc(last["name"], f.read())


def _cmd_close(text, m):
    close()
    return "Document closed, sir."


COMMANDS = [(re.compile(r"^\W*(?:jarvis\W+)?(?:please\W+)?(?:(?:send|save|put|move)\s+(?:this|it|that|the\s+(?:file|"
                        r"document|doc|pdf|photo|picture|image))\s+(?:to|on|onto)\s+(?:my\s+|the\s+)?(?:pc|laptop|"
                        r"computer)|(?:bunu\s+|onu\s+|dosyay[ıi]\s+)?(?:pc|bilgisayar|laptop)\w*\W{0,2}(?:ye|ya|e|a)?\s*"
                        r"(?:g[öo]nder|kaydet|at|yolla))\W*$", re.I), _cmd_to_pc),
            (re.compile(r"^\W*(?:please\s+)?(?:close|clear|forget|end|drop)\W+(?:the\s+|that\s+|this\s+)?"
                        r"(?:doc|docs|dock|document|dodge|pdf|file|duck)\b\W*$", re.I), _cmd_close)]
ROUTES = {"POST /doc": _route_doc}
