"""Jarvis phones him: a WhatsApp voice call from the number he writes from. The call itself, the listening and the talking, is a
program of its own (call/, service jarvis-call); what he says in it comes back here as every other message does, on the channel "call".

"call me" / "beni ara" rings at once, without a model."""
import datetime
import json
import re
import threading
import urllib.request

from .. import brain, config
from ..log import log

URL = "http://127.0.0.1:8771"
RINGS = 130                      # seconds: his voice is made, it rings 45 seconds, and a little more
_POLITE = r"(?:(?:hey|ok(?:ay)?|jarvis|please|now|can you|could you|hadi|l[üu]tfen|[şs]imdi|kanka|bi|bir)\W+)*"
CALL_ME = re.compile(r"^\W*" + _POLITE + r"(?:(?:call|ring|phone) me(?: up| back)?|give me a (?:call|ring)|"
                     r"beni (?:(?:bi|bir|geri|telefonla) )?ara(?:sana|r ?m[ıi]s[ıi]n|yabilir ?misin)?)"
                     r"(?:\W+(?:please|now|back|jarvis|on (?:whatsapp|the phone)|kanka|l[üu]tfen|[şs]imdi))*\W*$", re.I)


def _get():
    with urllib.request.urlopen(URL + "/state", timeout=5) as r:
        return json.loads(r.read())


def ring(say):
    """Rings him and says this when he answers. (answered, why not); comes back when he has answered or will not."""
    try:
        req = urllib.request.Request(URL + "/call", data=json.dumps({"say": say}).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=RINGS) as r:
            d = json.loads(r.read())
    except Exception as e:
        d = {"why": str(e)[:150]}
    log("phone", "he answered" if d.get("answered") else "no call: %s" % d.get("why"))
    return bool(d.get("answered")), str(d.get("why") or "")


_notify = [None]                 # set by start(): how he is told that it did not work


def start(ctx):
    _notify[0] = ctx.notify


def _greeting(turkish):
    h = datetime.datetime.now(config.TZ).hour
    if turkish:
        return "Buyurun efendim, aramamı istemiştiniz."
    return "Good %s, sir. You wanted me to call." % ("morning" if 5 <= h < 12 else "afternoon" if 12 <= h < 18 else "evening")


def _cmd_call(text, m):
    tr = brain.in_turkish(text)
    if brain.CURRENT.get("via") == "call":
        return "Zaten telefondayız efendim." if tr else "We are on the phone already, sir."
    try:
        now = _get()
    except Exception as e:
        log("phone", "the calling program does not answer:", str(e)[:100])
        return "Telefonum şu an çalışmıyor efendim." if tr else "My phone is not running right now, sir."
    if now.get("calling"):
        return "Zaten telefondayız efendim." if tr else "We are on the phone already, sir."
    if not now.get("connected"):
        return "Aramalar için şu an bağlı değilim efendim, birazdan tekrar dene." if tr else \
            "I am not connected for calls right now, sir. Try again in a minute."

    def job():
        answered, why = ring(_greeting(tr))
        if not answered and not re.search(r"did not answer|timeout|reject|declin|busy|hangup", why, re.I) and _notify[0]:
            _notify[0](("Seni arayamadım efendim: %s" if tr else "I could not call you, sir: %s") % why)
    threading.Thread(target=job, daemon=True).start()
    return "Arıyorum efendim." if tr else "Calling you, sir."


COMMANDS = [(CALL_ME, _cmd_call)]
