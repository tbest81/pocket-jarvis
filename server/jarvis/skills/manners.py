"""When Jarvis may speak up by himself. Everything he says unasked (a question how it went, a hint, a nudge) goes through say() here. What
he was told to say does not: reminders, calls, trades, alerts, mails.

Like a man with manners: not at night, not before he is up, not while he studies or is on the phone, seldom (MOST a day, GAP apart), less
when nobody answers, and not at all when he was told to be quiet. There is no switch to learn: "not now", "sus biraz", "bunu sorma" in any
words is understood by the model, which calls be_quiet."""
import datetime
import re
import threading
import time

from .. import brain, config, storage
from ..log import log

STATE = "manners.json"
MOST, GAP = 4, 75 * 60                          # a day, and seconds between two
IGNORED = 2                                     # so many in a row without a word from him: then half as often
HOURS = (9, 23)                                 # he is never written to unasked outside of these (the evening word: until midnight)
LATE_RISER = 12                                 # o'clock: until then (and two hours more) only when there is a sign that he is up
ANSWER_IN = 4 * 3600
ABOUT = {"nudge": "nudge d\u00fcrtme laptop bilgisayar", "break": "break mola nudge d\u00fcrtme", "evening": "evening ak\u015fam "
        "summary \u00f6zet",
         "how": "question soru how nas\u0131l", "exam": "exam s\u0131nav study ders \u00e7al\u0131\u015fma",
                 "battery": "battery \u015farj pil phone telefon",
         "mail": "mail mailler posta gmail email inbox", "alarm": "alarm wake uyand\u0131rma", "holiday": "shopping holiday "
                 "al\u0131\u015fveri\u015f market tatil", "morning": "briefing morning sabah "
                 "\u00f6zet haber"}


def _load():
    st = storage.load(STATE, {})
    for key, empty in (("sent", []), ("quiet", 0), ("never", [])):
        st.setdefault(key, empty)
    return st


def _change(fn):
    with storage.lock(STATE):
        st = _load()
        out = fn(st)
        storage.save(STATE, st)
    return out


_EMPTY = set("the about for with any more how was did are you your his that this what when bana beni bunu sunu onu bir daha hakki artik "
             "ile icin askin quest messa stuff thing every remin writi telli sorma sormy yazma soyle konus gibi hep stop dont".split())
MONEY = {"trade", "islem", "posit", "pozis", "bingx", "price", "fiyat", "alert", "bank", "banka", "unicr"}


def stems(text):
    """The beginnings of its words without Turkish letters: "kimyadan", "Kimya" and "KİMYA" are the same. Words that say nothing are left
    out ("stop asking about ...")."""
    return {w.translate(brain._PLAIN).lower()[:5] for w in re.findall(r"[^\W\d_]{3,}", str(text))} - _EMPTY


# ---------------------------------------------------------------- is this a moment for it?
def heard(now):
    """When he last said anything to Jarvis, anywhere."""
    rows = [r["t"] for r in brain.talk() if r["t"] <= now + 60]
    return rows[-1] if rows else 0


def is_up(now, within=2400):                     # seconds
    """Is he really up, or did he only look at the clock? None: there is nothing that could tell."""
    from . import activity, where
    st = where._load()
    if now - heard(now) < within / 2 or any(now - r[1] < within / 2 for r in activity._load()["days"].get(activity._day(now), [])[-1:]):
        return True
    if not st["on"] or not st["screen"] or now - st["screen"][-1][0] > 30 * 3600:
        return None
    return sum(max(0, min(now, now if b is None else b) - max(a, now - within)) for a, b in st["screen"][-40:]) >= 240


def studies(now):
    from . import activity
    rows = activity.spans(activity._day(now))
    return bool(rows) and now - rows[-1][1] < 400 and any(k == "study" and now - e < 400 for _, e, k, _ in rows[-4:])


def unanswered(st, now):
    """How many of his own messages in a row he left without a word."""
    last, n = heard(now), 0
    for t, *_ in reversed(st["sent"]):
        if last >= t or now - t > 3 * 86400:
            break
        n += now - t > ANSWER_IN
    return n


def unwanted(kind, text="", st=None):
    """Did he say that he does not want to hear about this?"""
    have = stems("%s %s" % (ABOUT.get(kind, kind), text))
    return any(_all_in(stems(x), have) for x in _never(st or _load()))


def _never(st):
    """What he does not want to hear about at this moment: ["chemistry", ...]."""
    return [x for x, until in st["never"] if not until or time.time() < until]


def _all_in(some, have):
    """"mails" and "mail", "ders" and "dersi" are the same too."""
    return bool(some) and all(any(h.startswith(w) or w.startswith(h) for h in have) for w in some)


def why_not(kind, text="", now=None, while_he_studies=False):
    """None when he may say it now, else the reason (for the log)."""
    from . import phone
    now, st = now or time.time(), _load()
    clock = datetime.datetime.fromtimestamp(now, config.TZ)
    if now < st["quiet"] and not (while_he_studies and st.get("studying")):
        return "he wants quiet"
    if unwanted(kind, text, st):
        return "he does not want to hear about it"
    if not HOURS[0] <= clock.hour < (24 if kind == "evening" else HOURS[1]):
        return "at this hour"
    if clock.hour < LATE_RISER + 2:
        up = is_up(now)
        if up is False or up is None and clock.hour < LATE_RISER:
            return "he may be asleep"
    if clock.hour >= HOURS[1] and is_up(now) is False:
        return "he may be asleep"
    if phone.on_the_phone():
        return "on the phone"
    if now - heard(now) < 120:
        return "in the middle of a talk"
    if not while_he_studies and studies(now):
        return "he studies"
    tired = unanswered(st, now) >= IGNORED
    today = [t for t, *_ in st["sent"] if config.his_day(t) == config.his_day(now)]
    if len(today) >= (MOST // 2 if tired else MOST):
        return "enough for today"
    if today and now - today[-1] < GAP * (3 if tired else 1):
        return "too soon after the last one"
    return None


def say(send, kind, text, now=None, while_he_studies=False):
    """Say it if this is the moment. True: he has it. False: not now, or WhatsApp did not take it; the caller tries again later."""
    with _one:                                  # four threads come here: each would find that nothing has been said for a while
        return _say(send, kind, text, now or time.time(), while_he_studies)


def _say(send, kind, text, now, while_he_studies):
    why = why_not(kind, text, now, while_he_studies)
    if why:
        if _last_why.get(kind) != why:
            _last_why[kind] = why
            log("manners", kind, "held back:", why)
        return False
    if send(text) is False:
        return False
    _last_why.pop(kind, None)
    _change(lambda st: st.update(sent=(st["sent"] + [[now, kind, text[:300]]])[-40:]))
    brain.said_by_himself(text)
    log("manners", "said by himself:", kind)
    return True


_last_why, _one = {}, threading.Lock()


def in_turkish():
    """The language he writes in these days: that of most of his last messages."""
    signs = [brain._signs(text) for role, text in brain._history()[-16:] if role == "user"]
    tr, en = sum(a > b for a, b in signs), sum(b > a for a, b in signs)
    return tr >= en


def BESIDE(now=None):
    """What he asked him by himself and has heard nothing about: his next message may be the answer."""
    now, st = now or time.time(), _load()
    if not st["sent"]:
        return ""
    t, kind, text = st["sent"][-1]
    return "" if heard(now) >= t or now - t > 12 * 3600 else (
        "(At %s you wrote to him by yourself: \u00ab%s\u00bb His message may be the answer to it; if it is, take it up as one does in "
        "a talk and do what it asks for with the right tool. If it is about something else, leave it.)" % (
            datetime.datetime.fromtimestamp(t, config.TZ).strftime("%H:%M"), text))


# ---------------------------------------------------------------- what he says about it
def be_quiet(hours: float, about: str = "") -> str:
    """He wants to be left alone, or not to be asked or told about something by you: "not now", "leave me alone", "stop asking about the
    exam", "sus biraz", "bir daha bunu sorma", "sabah sabah yazma". hours: how long (0 = until he says otherwise; "not now" = 3, "today" =
    12). about: the one thing in his own words ("chemistry", "mola", "the evening summary"), empty for everything you say unasked.
    Reminders, calls, trades and mails he has set up still come."""
    now, what = time.time(), " ".join(str(about).split())[:60]
    try:
        hours = float(hours)
    except (TypeError, ValueError):
        hours = 3.0
    hours = min(max(0.0, hours), 24 * 365) if hours == hours else 3.0
    if stems(what) & MONEY:
        return ("FAILED - not changed: what concerns his money (trades, price alerts, the bank) always comes. A price alert can be removed "
                "with remove_price_alert.")
    if stems(what):
        until = now + hours * 3600 if hours else 0
        _change(lambda st: st.update(never=([x for x in st["never"] if stems(x[0]) != stems(what)] + [[what, until]])[-20:]))
        return "You will not bring that up by yourself %s (%s)." % (
            "until %s" % datetime.datetime.fromtimestamp(until, config.TZ).strftime("%a %H:%M") if hours else "any more", what)
    until = now + (hours or 24 * 365) * 3600
    _change(lambda st: st.update(quiet=until, studying=False))
    return "You write nothing by yourself %s. Reminders, calls, trades and mails still come, and what he asks you answer as ever." % (
        "until %s" % datetime.datetime.fromtimestamp(until, config.TZ).strftime("%a %H:%M") if hours else "until he wants it again")


def leave_him_to_study(hours):
    """He said that he is studying. What cannot wait (nothing will wake him for the exam) still comes."""
    until = time.time() + hours * 3600
    _change(lambda st: st["quiet"] < until and st.update(quiet=until, studying=True))


def speak_again(about: str = "") -> str:
    """He wants you to speak up by yourself again after be_quiet: about one thing, or about everything when about is empty."""
    what = stems(about)

    def back(st):
        st["never"] = [x for x in st["never"] if what and not _all_in(what, stems(x[0])) and not _all_in(stems(x[0]), what)]
        if not what:
            st["quiet"] = 0
    _change(back)
    return "You speak up by yourself again when it is worth it."


def NOW():
    st, now, out = _load(), time.time(), []
    if now < st["quiet"]:
        out.append("He asked you to be quiet, so you write nothing by yourself until %s. What he asks you answer as ever, "
                   "without a word about that." % (
            datetime.datetime.fromtimestamp(st["quiet"], config.TZ).strftime("%a %d %b %H:%M")))
    if _never(st):
        out.append("He does not want you to bring up by yourself: %s." % ", ".join(_never(st)))
    return " ".join(out)


# What can mean nothing else. 2 Jan: "bana bugün bi şey sorma ya" was answered "as you wish", and nothing was noted.
_LEAVE_ME = re.compile(
    r"\b(?:leave me alone|be quiet|shut up|stop (?:asking|messaging|texting|nudging|bothering|disturbing) me|"
    r"do(?:n['’]?t| not) (?:bother|disturb|text|message|nudge) me|do(?:n['’]?t| not) ask me (?:any ?(?:thing|more)|again)|"
    r"(?:sus|susar m[ıi]s[ıi]n|sessiz ol|rahat b[ıi]rak|rahats[ıi]z etme)\b(?! (?:diye|dedi))|"
    r"(?:bug[üu]n|bi(?:r)? ?daha|art[ıi]k|[şs]u ?an|bi(?:r)? s[üu]re|sabah|ak[şs]am)\b(?: \w+){0,3} (?:sorma|yazma|konu[şs]ma)\b)", re.I)


def INSTEAD(text):
    """The model has twice only said that it will be quiet."""
    if not _LEAVE_ME.search(text):
        return None
    from .. import brain
    be_quiet(12 if re.search(r"bug[üu]n|today", text, re.I) else 3)
    return "Peki, sir." if brain.in_turkish(text) else "Very well, sir."


MUST = [(_LEAVE_ME, {"be_quiet"})]
TOOLS = [be_quiet, speak_again]
RULE = (
    "SPEAKING UNASKED: a few times a day you write to him by yourself (how something went, a hint, a nudge). When he shows in any "
    "words that he wants quiet or does not want to hear about something, call be_quiet at once, answer in three or four words, and do "
    "not explain or ask back. When he is only short or busy, be short too.")
CLAIMS = [(re.compile(r"\bI(?:'ll| will) (?:be quiet|stay quiet|keep quiet|leave you (?:alone|in peace)|stop (?:asking|writing|nudging))\b|"
                      r"\bI won'?t (?:ask|bring (?:it|that) up|bother|disturb|write|nudge)\b|\bnot another word\b|"
                      r"\b(?:bir daha sormam|sormayaca[\u011fg][\u0131i]m|rahats[\u0131i]z etmem|rahats[\u0131i]z "
                      r"etmeyece[\u011fg]im|susuyorum|sustum|"
                      r"sessiz kal[\u0131i]r[\u0131i]m|yazmam|yazmayaca[\u011fg][\u0131i]m)\b", re.I), {"be_quiet"})]
