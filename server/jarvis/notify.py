"""Sending him a WhatsApp message through the local bridge."""
import json
import re
import urllib.request

from . import config
from .log import log


def whatsapp(text):
    t = re.sub(r"\*\*(.+?)\*\*", r"*\1*", text or "", flags=re.S)     # WhatsApp bold is *single*
    t = re.sub(r"(?m)^#{1,6}\s*(.+)$", r"*\1*", t)
    req = urllib.request.Request(config.WHATSAPP_PUSH + "/send", data=json.dumps({"text": t}).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=15).read()
        return True
    except Exception as e:
        log("notify", "WhatsApp send failed:", str(e)[:150])
        return False
