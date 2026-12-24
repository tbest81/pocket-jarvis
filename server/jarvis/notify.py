"""Sending him a message: WhatsApp through the local bridge, and the same text as a notice on the laptop when the
Jarvis app is running there (it is reached through the reverse tunnel; when it is off, nothing happens)."""
import json
import re
import threading
import urllib.request

from . import config
from .log import log

PC_URL = "http://127.0.0.1:8768/notify"


def to_pc(text):
    """Best effort, in the background: a laptop that is off or asleep must never delay or break WhatsApp."""
    plain = re.sub(r"(?<![\w*])\*+([^*\n]+?)\*+(?![\w*])", r"\1", text or "")       # the laptop shows no WhatsApp bold

    def push():
        try:
            tok = open(config.secret_path("pc_token.txt"), encoding="utf-8").read().strip()
            req = urllib.request.Request(PC_URL, data=json.dumps({"text": plain}).encode("utf-8"), method="POST",
                                         headers={"Content-Type": "application/json", "X-Token": tok})
            urllib.request.urlopen(req, timeout=5).read()
        except Exception:
            pass                                    # the laptop app is not running: WhatsApp alone is enough
    t = threading.Thread(target=push, daemon=True)
    t.start()
    return t


def whatsapp(text):
    t = re.sub(r"\*\*(.+?)\*\*", r"*\1*", text or "", flags=re.S)     # WhatsApp bold is *single*
    t = re.sub(r"(?m)^#{1,6}\s*(.+)$", r"*\1*", t)
    req = urllib.request.Request(config.WHATSAPP_PUSH + "/send", data=json.dumps({"text": t}).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    to_pc(text)
    try:
        urllib.request.urlopen(req, timeout=15).read()
        return True
    except Exception as e:
        log("notify", "WhatsApp send failed:", str(e)[:150])
        return False
