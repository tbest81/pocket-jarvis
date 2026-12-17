"""Documents he sends (PDF, image, text): stored, summarized, and attached to his next questions for one hour."""
import base64
import os
import re
import time

from .. import config, llm, storage

DOCS_DIR = config.data_path("docs")
INFO = "current_doc.json"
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


def close():
    try:
        os.remove(config.data_path(INFO))
    except FileNotFoundError:
        pass


def _route_doc(req):
    from .. import brain
    mime = (req.get("mime") or "").split(";")[0]
    name = req.get("name") or "file"
    if mime not in TYPES:
        return {"reply": "I can read PDF, PNG, JPG, WEBP and TXT files, sir. Export slides or Word files as PDF "
                         "first. This one is: " + (mime or "unknown")}
    data = base64.b64decode(req.get("data_b64", ""))
    if len(data) > 18 * 1024 * 1024:
        return {"reply": "That file is bigger than 18 MB, sir. Split it or send fewer pages."}
    path = os.path.join(DOCS_DIR, "%d_%s" % (time.time(), re.sub(r"[^A-Za-z0-9._-]", "_", name)[:80]))
    with open(path, "wb") as f:
        f.write(data)
    for old in os.listdir(DOCS_DIR):                       # keep two weeks of documents
        p = os.path.join(DOCS_DIR, old)
        if p != path and time.time() - os.path.getmtime(p) > 14 * 86400:
            os.remove(p)
    storage.save(INFO, {"path": path, "mime": mime, "name": name, "t": time.time()})
    task = (req.get("caption") or "").strip() or "Summarize this document in a clear structure and list the key concepts I should know."
    return {"reply": brain.ask("(document: %s) %s" % (name, task))}


def _cmd_close(text, m):
    close()
    return "Document closed, sir."


COMMANDS = [(re.compile(r"^\W*(?:please\s+)?(?:close|clear|forget|end|drop)\W+(?:the\s+|that\s+|this\s+)?"
                        r"(?:doc|docs|dock|document|dodge|pdf|file|duck)\b\W*$", re.I), _cmd_close)]
ROUTES = {"POST /doc": _route_doc}
