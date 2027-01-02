"""Jarvis phones him: a WhatsApp voice call from the number he writes from. The call itself, the listening and the talking, is a
program of its own (call/, service jarvis-call); what he says in it comes back here as every other message does, on the channel "call".

"call me" / "beni ara" rings at once, without a model. A reminder he has not seen after a few minutes is followed by a call, and one he
asked to be called for ("call me at seven", "wake me up at eight") rings at its time; reminders.py asks next_ring() about both.
"don't call me" / "beni arama" ends the calls he did not ask for, "you can call me" / "beni arayabilirsin" allows them again.

Every call is written down (calls.json), and the last ones stand in every prompt: he knows on WhatsApp and on the laptop that he rang, why,
and whether he was answered. The words themselves are in the common history already.
  POST /called {"event": "begun" / "over", "by": "him" / "jarvis", "seconds", "deaf"} -> {"say"?}   (from call/phone.go;
  deaf: nothing of his came over the line, and the program rings once more by itself)"""
import datetime
import json
import re
import threading
import time
import urllib.request

from .. import brain, config, notify, storage
from ..log import log
from . import where

URL = "http://127.0.0.1:8771"
RINGS = 130                      # seconds: his voice is made, it rings 45 seconds, and a little more
_POLITE = r"(?:(?:hey|ok(?:ay)?|jarvis|please|now|can you|could you|hadi|l[üu]tfen|[şs]imdi|kanka|bi|bir)\W+)*"
CALL_ME = re.compile(r"^\W*" + _POLITE + r"(?:(?:call|ring|phone) me(?: up| back)?|give me a (?:call|ring)|"
                     r"beni (?:(?:bi|bir|geri|telefonla) )?ara(?:sana|r ?m[ıi]s[ıi]n|yabilir ?misin)?)"
                     r"(?:\W+(?:please|now|back|jarvis|on (?:whatsapp|the phone)|kanka|l[üu]tfen|[şs]imdi))*\W*$", re.I)


def _get():
    with urllib.request.urlopen(URL + "/state", timeout=5) as r:
        return json.loads(r.read())


CALLS = "calls.json"
KEEP = 30


def _write(row):
    with storage.lock(CALLS):
        storage.save(CALLS, (storage.load(CALLS, []) + [row])[-KEEP:])


def ring(say, why):
    """Rings him and says this when he answers. why: the reason, in English, as Jarvis will remember it. (answered, why not, did his
    phone ring at all); comes back when he has answered or will not."""
    t0, say = time.time(), notify._addressed(say)
    try:
        req = urllib.request.Request(URL + "/call", data=json.dumps({"say": say}).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=RINGS) as r:
            d = json.loads(r.read())
    except Exception as e:
        d = {"why": str(e)[:150], "rang": False}
    answered, no = bool(d.get("answered")), str(d.get("why") or "")
    rang = answered or bool(d.get("rang", True))          # (a program that does not say so is an older one: it has rung)
    log("phone", "he answered" if answered else "%s: %s" % ("no answer" if rang else "his phone did not ring", no))
    if rang:
        _write({"t": t0, "by": "jarvis", "why": why, "say": say, "answered": answered, **({} if answered else {"no": no})})
    if answered:
        brain.note("(You phoned me: %s.)" % why, say, "call")
    return answered, no, rang


def _missed(now):
    """The last call he did not answer, if they have not spoken on the phone since."""
    last = (storage.load(CALLS, []) or [{}])[-1]
    return last if last.get("by") == "jarvis" and not last.get("answered") and now - last["t"] < 3 * 3600 else None


def _route_called(req):
    now = time.time()
    if req.get("event") == "over":
        with storage.lock(CALLS):
            rows = storage.load(CALLS, [])
            for r in reversed(rows):
                if r["answered"] and r["by"] == req.get("by"):
                    r.setdefault("secs", int(req.get("seconds") or 0))
                    if req.get("deaf"):
                        r["deaf"] = True
                    break
            storage.save(CALLS, rows)
        return {}
    missed = _missed(now)
    say = missed["say"] if missed else "Yes, sir?"
    _write({"t": now, "by": "him", "answered": True})
    brain.note("(I phoned you.)", say, "call")
    return {"say": say}


def NOW():
    """The last calls, for every prompt."""
    now, out = time.time(), []
    for r in reversed(storage.load(CALLS, [])[-5:]):
        if now - r["t"] > 86400:
            break
        when = datetime.datetime.fromtimestamp(r["t"], config.TZ)
        day = "" if when.date() == datetime.datetime.fromtimestamp(now, config.TZ).date() else "yesterday "
        deaf = "; you could not hear him, the line carried only your voice, so you rang again" if r.get("deaf") else ""
        long = ("" if "secs" not in r else ", %d min" % round(r["secs"] / 60) if r["secs"] >= 90 else ", %d seconds" % r["secs"]) + deaf
        out.append(day + when.strftime("%H:%M ") + (
            "he phoned you" + long if r["by"] == "him" else "you phoned him (%s), he %s%s" % (
                r["why"], "answered" if r["answered"] else "did not answer", long)))
    return "YOUR PHONE CALLS WITH HIM, the last first: %s." % "; ".join(out) if out else ""


def on_the_phone():
    """Is he on the phone with Jarvis, or does it ring? For the laptop: "yes, Jarvis" into the phone must not wake the one beside him."""
    try:
        with urllib.request.urlopen(URL + "/state", timeout=.4) as r:
            return bool(json.loads(r.read()).get("calling"))
    except Exception:
        return False


ROUTES = {"POST /called": _route_called}
STATUS = {"on_call": on_the_phone}


# ---------------------------------------------------------------- has he seen it, and when is he called
OFF = "phone_off.txt"
UNSEEN = 4 * 60                  # seconds after which a reminder nobody has looked at is followed by a call
AGAIN = {False: 6 * 60, True: 3 * 60}          # and the pause before the next try, for a call he did not ask for and one he did
TRIES = {False: 2, True: 3}
SOON = 15                        # seconds until the next try when his phone did not even ring (31 Dec: the calling program was just being
#                                  updated, that counted as a try, and he was called three minutes late)
OVER = 45 * 60                   # older than this it is no news any more
QUIET = range(0, 7)              # hours in which only the calls ring that he asked for


def seen_since(t):
    """Has he looked at WhatsApp or at the laptop since then? None: nobody can tell (he may have switched the blue ticks off)."""
    from . import activity
    if any(r["t"] > t and r["via"] != "call" for r in brain.talk()):
        return True                                       # he wrote or said something
    rows = activity._load()["days"].get(activity._day(time.time()), [])
    if rows and rows[-1][1] > t + 20:                     # he sits at the laptop, where it came up with a sound
        return True
    try:
        read = float(_get().get("read") or 0)
    except Exception:
        return None
    return read >= t - 2 if read else None


def next_ring(item, now):
    """What is to be done about a reminder that was sent: "ring", "over" (nothing any more), or None: wait."""
    asked, tries, sent = bool(item.get("call")), item.get("rung", 0), item["sent_at"]
    if item.get("spot") and where.away_from(item["spot"]) is not False:
        return "over"                                     # he has left the shop
    if now - sent > OVER or tries >= TRIES[asked] or item.get("repeat") and not asked:
        return "over"                                     # (the glass of water of every day is no reason to ring)
    failed = item.get("failed", 0)
    if failed and now - item["failed_at"] < SOON * 2 ** min(max(failed - 3, 0), 4):         # 15 seconds three times, then slower
        return None
    if asked and not tries:
        return "ring"
    if not asked and (storage.read_text(OFF).strip() or datetime.datetime.fromtimestamp(now, config.TZ).hour in QUIET):
        return "over"
    seen = seen_since(sent)
    if seen or seen is None and not asked:
        return "over"
    return "ring" if now - (item["rang_at"] if tries else sent) >= (AGAIN[asked] if tries else item.get("wait", UNSEEN)) else None


WAKE = re.compile(r"\bwake|\bget up|uyan|\bkalk", re.I)


_WAKE_ONLY = re.compile(r"\b(?:wak\w+|get "
                        r"up|up|time|to|it'?s|is|me|him|uyan\w*|kalk\w*|vakti|zaman[ıi]|saati|beni|sizi|alarm\w*|call)\b|[,.:;!]",
                        re.I)


def _good_morning(text, tr):
    """Who is rung out of bed hears the hour, what else he wanted to be told, and what the day wants from him."""
    from . import school
    now = datetime.datetime.now(config.TZ)
    try:
        ahead = [e for e in school.upcoming(True) + school.upcoming(False) if e["days"] == 0 and not school.over(e)]
    except Exception:
        ahead = []
    what = ", ".join("%s%s" % (e["title"], " " + datetime.datetime.fromtimestamp(e["ts"],
            config.TZ).strftime("%H:%M") if e.get("timed") else "")
                     for e in ahead[:2])
    more = " ".join(_WAKE_ONLY.sub(" ", text).split())
    more = " %s%s." % (more[:1].upper(), more[1:]) if len(more.split()) > 1 else ""
    clock, morning = now.strftime("%H:%M").lstrip("0") if now.hour else now.strftime("%H:%M"), 4 <= now.hour < 12
    if tr:
        return ("Günaydın efendim. Saat %s, kalkma vakti." if morning else "Kalkma vakti efendim, saat %s.") % clock + more + (
            " Bugün: %s." % what if what else "")
    return ("Good morning, sir. It is %s, time to get up." if morning else "Time to get up, sir, it is %s.") % clock + more + (
        " Today: %s." % what if what else "")


def words(item):
    """What he says when he is answered."""
    text, tr = item["text"].strip().rstrip("."), item["tr"] if "tr" in item else brain.in_turkish(item["text"])
    if item.get("call") and WAKE.search(text):
        return _good_morning(text, tr)
    if item.get("call"):
        return ("Efendim, bu saatte aramamı istemiştiniz: %s." if tr else "Sir, you asked me to call you now: %s.") % text
    return ("Efendim, mesajımı görmediniz, o yüzden arıyorum: %s." if tr else
            "Sir, you have not seen my message, so I am calling: %s.") % text


_notify = [None]                 # set by start(): how he is told that it did not work


def start(ctx):
    _notify[0] = ctx.notify


def tell(start, text):
    """A message that belongs to a call. False: WhatsApp did not take it."""
    return _notify[0] is not None and _notify[0](start + text) is not False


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
        return "Aramalar için şu an bağlı değilim efendim, birazdan tekrar deneyin." if tr else \
            "I am not connected for calls right now, sir. Try again in a minute."

    def job():
        answered, why, rang = ring(_greeting(tr), "he had asked you to")
        if not rang and "call already" not in why and _notify[0]:
            _notify[0](("Sizi arayamadım efendim: %s" if tr else "I could not call you, sir: %s") % why)
    threading.Thread(target=job, daemon=True).start()
    return "Arıyorum efendim." if tr else "Calling you, sir."


def _cmd_off(text, m):
    storage.write_text(OFF, "off")
    return "Tamam efendim, siz istemeden aramam." if brain.in_turkish(text) else "Very well, sir. I will not call unless you ask me to."


def _cmd_on(text, m):
    storage.write_text(OFF, "")
    return "Tamam efendim, görmediğiniz hatırlatmalarda ararım." if brain.in_turkish(text) else \
        "Good, sir. I will call when you have not seen a reminder."


_END = r"(?: (?:again|any ?more|by yourself|please|sir|jarvis|kanka|bir daha|art[ıi]k))*\W*$"
COMMANDS = [(CALL_ME, _cmd_call),
            (re.compile(r"^\W*(?:jarvis\W+)?(?:please )?(?:(?:don'?t|do not|never|stop) call(?:ing)? me|"
                        r"(?:art[ıi]k |bir daha )?beni (?:art[ıi]k |bir daha )?arama)" + _END, re.I), _cmd_off),
            (re.compile(r"^\W*(?:jarvis\W+)?(?:you (?:can|may) call me|(?:art[ıi]k )?beni (?:art[ıi]k )?arayabilirsin)" + _END, re.I),
             _cmd_on)]
RULE = ("PHONE: you can ring him on WhatsApp and talk to him. When he wants to be called, phoned or woken at a time or in a while, use "
        "set_reminder with call=true; \"call me\" alone rings at once by itself. A reminder he has not seen for %d minutes is followed by "
        "a call of its own (not between midnight and 7), so do not promise more than that." % (UNSEEN // 60))
