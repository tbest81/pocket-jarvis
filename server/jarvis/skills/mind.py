"""What is going on in his life: he says it in passing ("I see the dentist on Thursday", "yarın maç var") and it is not lost, and
afterwards Jarvis asks how it went, as a person would.

A few minutes after a talk has ended, what he said in it is read once by a small model. It writes down what is ahead of him or on his
mind, when that is, and whether it would be natural to ask about it later; it also says what has been settled meanwhile. Code checks the
answer: dates, the number of things, no double entries. He is not told that something was noted (28 Dec: "it saves things by itself all
the time"); it just stands in HIS LIFE, and goes away by itself. Long-term memory (memory.py) is something else: that holds only what he
asked for.

At most ROUNDS readings a day, only his own words count, and a question goes through manners.py, so never at a bad moment and never
twice."""
import datetime
import json
import re
import threading
import time

from .. import brain, config, llm, paid, storage
from ..log import log
from . import manners, where

STATE = "mind.json"
PAUSE, LATEST = 150, 15 * 60                    # seconds: the talk has ended, or it has gone on for so long
ROUNDS, MOST, FRESH = 40, 25, 4                 # readings a day, things kept, new ones from one talk
STALE = 12 * 86400                              # without a day it is forgotten after so long, with one three days after it
ASK_WITHIN = 20 * 3600                          # later than that after the right moment nobody asks any more
READ = (
    "You are the quiet memory of a personal assistant. Below is what the user said to him in the last talk, with the time, and what is "
    "known already. Write down ONLY what is going on in the user's own life and will still matter in some hours or days:\n"
    "- something he is going to do or that will happen: an appointment, a visit, a trip, a meeting with somebody, a match he wants to "
    "see, a parcel, something he is waiting for;\n"
    "- something that weighs on him or that he is glad about and that a friend would come back to: he is ill, he argued with a friend, "
    "he starts at the gym.\n"
    "NOT: questions, orders to the assistant, reminders, tasks, shopping, exam dates (those are kept elsewhere), prices, trades, "
    "anything about the assistant himself or its programs, tests, jokes, single words, and nothing that only the assistant said. Most "
    "talks hold nothing of the kind: then the lists are empty. Never invent a day, a name or a reason.\n"
    "For each one:\n"
    "what: in his language, at most 12 words, as a note about him (\"dentist on Thursday at 15:00\", \"Ece ile sinemaya gidiyor\").\n"
    "when: the local time it happens, YYYY-MM-DDTHH:MM (an evening is 20:00, a day without a time 12:00), or null when he did not say "
    "it.\n"
    "ask: when a friend would ask how it went, YYYY-MM-DDTHH:MM: an hour or two after it is over, for a trouble the next day about "
    "18:00; null when nobody would ask (something small, or nothing comes out of it).\n"
    "question: that question, one short sentence in his language, warm and plain, to a man addressed as sir or efendim (\"How was the "
    "dentist, sir?\", \"Sinema nasıldı efendim?\"); null when ask is null.\n"
    "over: the numbers of the known ones that are settled, cancelled, moved to another day (write it down anew then), or that he has "
    "told how they went.\n"
    "Answer with JSON only: {\"new\": [{\"what\", \"when\", \"ask\", \"question\"}], \"over\": [numbers]}")


def _load():
    st = storage.load(STATE, {})
    for key, empty in (("things", []), ("read", 0), ("rounds", {})):
        st.setdefault(key, empty)
    return st


def _change(fn):
    with storage.lock(STATE):
        st = _load()
        out = fn(st)
        storage.save(STATE, st)
    return out


def _clock(t, now=None):
    d = datetime.datetime.fromtimestamp(t, config.TZ)
    return d.strftime("%a %d %b %H:%M")


# ---------------------------------------------------------------- what he said
SMALL = re.compile(r"^\W*(?:trade|usage|health|memory|haf[ıi]za|takip|think:|deep:)\b", re.I)


def _said(since):
    """[(time, his words, what was answered)] after that time, without commands and what is too short to hold anything."""
    path, rows = config.data_path(brain.ARCHIVE), []
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 200000))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except FileNotFoundError:
        return []
    for line in lines:
        try:
            d = json.loads(line)
            t = datetime.datetime.fromisoformat(d["t"]).timestamp()
            u, a = str(d["u"]), str(d.get("a", ""))
        except (ValueError, KeyError, TypeError):
            continue
        if t > since:
            rows.append((t, " ".join(u.split())[:400], " ".join(a.split())[:160]))
    return rows


# "hastayım", "maça gidiyorum", "my interview": short, and yet about himself
HIMSELF = re.compile(r"\b(?:i(?:['’]?m|['’]?ll| am| have| had| will| got| lost| feel)|my|we['’]?re)\b|"
                     r"\w{2,}(?:[yıiuüae](?:y?[ıiuü]m|yorum|yom|yoruz)|[dt][ıiuü][mk]|[ae]c[ae][ğg][ıi]m|[ıi]?c[ae]m|[ıiuü]m var)\b", re.I)


def _worth(rows):
    def one(said):
        n = len(said.split())
        return n >= 3 or bool(HIMSELF.search(said)) and not life_has_it(said)
    return [r for r in rows if one(r[1]) and not SMALL.search(r[1]) and not r[1].startswith("(")]


def life_has_it(said):
    """"bugün ne yaptım", "neredeyim", "teşekkür ederim": a question or a politeness, no news."""
    return bool(re.search(r"\?|\b(?:ne\w*|kaç|nasıl|te[şs]ekk\w*|rica|what|where|how|thank\w*)\b", said, re.I))


def _due(st, now):
    """What he said since the last reading, when it is time to read it."""
    if st["rounds"].get(config.his_day(now), 0) >= ROUNDS or now < st.get("rest", 0):
        return None
    rows = _said(max(st["read"], now - 86400))
    if not rows or now - rows[-1][0] < PAUSE and now - rows[0][0] < LATEST:
        return None
    return rows


def _time(x, now):
    """A time from the model, or None. What lies more than two months away or is long past was misread."""
    try:
        d = datetime.datetime.fromisoformat(str(x))
    except ValueError:
        return None
    t = (d if d.tzinfo else d.replace(tzinfo=config.TZ)).timestamp()
    return t if now - 86400 < t < now + 62 * 86400 else None


_N = r"(?P<h>\d{1,2}|%s(?: %s)?)" % (paid.ONE, paid.ONE)
_HOUR = re.compile(r"(?<![\w:.,])(?:(?:at|saat|around|by|until|from) %s(?:[:.](?P<m>\d\d))?(?![\w:])|"
                   r"%s(?:[:.](?P<m2>\d\d)(?![\d:])|['’]?y?(?:[dt][ae]|[ae])(?:n|ki)?\b| ?(?:[ap]m|o'?clock)\b|"
                   r" (?:gibi|civar\w*|bu[çc]uk\w*|d[ae])\b))" % (_N, _N.replace("<h>", "<h2>")), re.I)


def named_hour(when, said):
    """Did he say that hour himself? 2 Jan: "we go out tomorrow, cinema or a concert" was kept as tomorrow 12:00, for want of an hour, and
    he was told that he had plans for the afternoon."""
    d = datetime.datetime.fromtimestamp(when, config.TZ)
    for m in _HOUR.finditer(said):
        h, minute = paid.number(m["h"] or m["h2"]), m["m"] or m["m2"]
        if h is not None and h <= 24 and int(h) % 12 == d.hour % 12 and (not minute or int(minute) == d.minute):
            return True
    return False


def _day(x):
    """The day of a thing, and the hour when he named one."""
    d = datetime.datetime.fromtimestamp(x["when"], config.TZ)
    return d.strftime("%a %d %b %H:%M") if x.get("sure") else d.strftime("%a %d %b") + (
        " in the evening" if d.hour >= 18 else "" if x["when"] < time.time() else ", he named no hour")


def _good(got, now, said=""):
    """What of the model's answer can be used: ([things], [numbers that are over]). said: his own words in that talk."""
    new = []
    for x in (got.get("new") or []) if isinstance(got, dict) else []:
        if not isinstance(x, dict) or not isinstance(x.get("what"), str):
            continue
        what = " ".join(x["what"].split())
        if not 3 <= len(what) <= 120 or len(new) >= FRESH:
            continue
        when, ask, question = _time(x.get("when"), now), _time(x.get("ask"), now), x.get("question")
        question = " ".join(question.split()) if isinstance(question, str) else ""
        fits = ask and ask >= now + 1800 and (not when or when <= ask <= when + 3 * 86400)
        if not fits or not 8 <= len(question) <= 160 or "?" not in question:
            ask, question = None, None
        new.append({"what": what, "when": when, "ask": ask, "question": question, "t": now,
                    "sure": bool(when and named_hour(when, said))})
    over = [int(n) for n in (got.get("over") or []) if str(n).lstrip("-").isdigit()] if isinstance(got, dict) else []
    return new, over


DAYS = manners.stems("monday tuesday wednesday thursday friday saturday sunday pazartesi salı çarşamba perşembe cuma cumartesi pazar today "
                     "tomorrow bugün yarın akşam sabah evening morning night gece saat going gidiyor gidecek")


def _same(a, b):
    """Do two notes speak of the same thing? Most of the words of the shorter one are in the other."""
    x, y = manners.stems(a["what"]) - DAYS, manners.stems(b["what"]) - DAYS
    near = not a["when"] or not b["when"] or abs(a["when"] - b["when"]) < 30 * 3600
    return near and bool(x and y) and len(x & y) >= .6 * min(len(x), len(y))


def read(now=None):
    """Read the last talk once. True when something was read."""
    now = now or time.time()
    st = _load()
    rows = _due(st, now)
    if rows is None:
        return False
    good = _worth(rows)
    if not good:
        _change(lambda s: s.update(read=rows[-1][0]))
        return False
    _change(lambda s: s.update(rounds={config.his_day(now): s["rounds"].get(config.his_day(now), 0) + 1}))
    d = datetime.datetime.fromtimestamp(now, config.TZ)
    late = " (He has not slept yet, so when he says tomorrow he means %s.)" % d.strftime("%A %Y-%m-%d") if where.still_up(now) else ""
    text = "%s\n\nNow it is %s.%s\n\nKnown already:\n%s\n\nWhat he said (the answers only help you to understand it):\n%s" % (
        READ, d.strftime("%A %Y-%m-%d %H:%M"), late,
        "\n".join("%d: %s%s" % (x["id"], x["what"], " (%s)" % _clock(x["when"]) if x["when"] else "") for x in st["things"]) or "nothing",
        "\n".join("[%s] HE: %s\n    ANSWER: %s" % (_clock(t), u, a) for t, u, a in good[-30:]))
    try:
        said = llm.text_of(llm.call([text], models=llm.quick(config.FAST_MODELS), deadline_s=40, extra_config={
            "response_mime_type": "application/json", "temperature": .1}))
        new, over = _good(json.loads(re.sub(r"^```(?:json)?|```$", "", said.strip()).strip()), now, " . ".join(u for _, u, _ in good))
    except Exception as e:                                      # whatever it was: three more tries, and then this talk is let go
        log("mind", "the last talk was not read:", repr(e)[:120])
        tries = st.get("tries", 0) + 1
        _change(lambda s: s.update({"tries": tries, "rest": now + 300 * tries} if tries < 4 else {"tries": 0, "read": rows[-1][0]}))
        return False

    def keep(s):
        s.update(read=rows[-1][0], tries=0, rest=0)
        s["things"] = [x for x in s["things"] if x["id"] not in over]
        for x in new:
            old = next((o for o in s["things"] if _same(o, x)), None)
            if old:                                         # he said it again, perhaps with another day
                x.update(id=old["id"], t=old["t"], when=x["when"] or old["when"],
                         sure=x["sure"] if x["when"] else old.get("sure", False))
                if not x["ask"] and (not x["when"] or x["when"] == old["when"]):
                    x.update(ask=old["ask"], question=old["question"])
                s["things"][s["things"].index(old)] = x
            else:
                x["id"] = s["last"] = s.get("last", 0) + 1
                s["things"].append(x)
        s["things"] = s["things"][-MOST:]
    _change(keep)
    if new or over:
        log("mind", "%d new, %d over" % (len(new), len(over)))
    return True


# ---------------------------------------------------------------- coming back to it
def _tidy(now):
    """What is long past goes away."""
    def old(x):
        end = max(x["when"] or 0, x["ask"] or 0)
        return now - end > 3 * 86400 if end else now - x["t"] > STALE
    if any(old(x) for x in _load()["things"]):
        _change(lambda s: s.update(things=[x for x in s["things"] if not old(x)]))


def _ripe(x):
    """When to ask: as noted, but a plan without an hour may be for the evening, so that is asked about on the day after."""
    if x["when"] and not x.get("sure"):
        d = datetime.datetime.fromtimestamp(x["when"], config.TZ)
        if (d.hour, d.minute) == (12, 0):
            return max(x["ask"], (d + datetime.timedelta(days=1)).replace(hour=11, minute=30).timestamp())
    return x["ask"]


def ask(send, now=None):
    """Ask how it went, when it is time. Nothing is asked while there are words of his that have not been read: he may have told it just
    now."""
    now, st = now or time.time(), _load()
    due = [x for x in st["things"] if x["ask"] and _ripe(x) <= now]
    if not due:
        return False
    late = [x["id"] for x in due if now - _ripe(x) > ASK_WITHIN]
    if late:
        _change(lambda s: [x.update(ask=None) for x in s["things"] if x["id"] in late])
        return False
    if _worth(_said(max(st["read"], now - 86400))):
        return False
    x = min(due, key=_ripe)
    if manners.unwanted("how", x["what"]):
        _change(lambda s: [y.update(ask=None) for y in s["things"] if y["id"] == x["id"]])
        return False
    if not manners.say(send, "how", x["question"], now):
        return False
    _change(lambda s: [y.update(ask=None, asked=now) for y in s["things"] if y["id"] == x["id"]])
    return True


def in_short(now):
    """For HIS LIFE (life.py puts it in)."""
    out = []
    for x in _load()["things"]:
        over = x["when"] and now > x["when"] + (0 if x.get("sure") else 6 * 3600)
        when = "%s%s" % (_day(x), ", over" if over else "") if x["when"] else ""
        out.append("%s (%s)" % (x["what"], "; ".join(y for y in (when, "said %s" % _clock(x["t"]), "you have asked him how it went" if
                                                                 x.get("asked") else "") if y)))
    out += ['"%s" (said %s%s)' % (u[:120], _clock(t), _meant(t, u)) for t, u in _just_said(now)]
    return "On his mind, he told you in passing: %s." % " / ".join(out) if out else ""


_AHEAD = re.compile(r"\b(?:yar[ıi]n\w*|bu "
                    r"(?:ak[şs]am|gece|hafta\w*)|ak[şs]ama?|haftaya|(?:pazartesi|sal[ıi]|[çc]ar[şs]amba|per[şs]embe|cuma|cumartesi|pazar)"
                    r"(?: g[üu]n[üu])?|tomorrow|tonight|this (?:evening|week\w*)|next \w+|on "
                    r"(?:mon|tues|wednes|thurs|fri|satur|sun)day)\b", re.I)
AN_ORDER = re.compile(r"\b(?:hat[ıi]rlat\w*|uyand[ıi]r\w*|ara|kur|ekle|sil|iptal|remind|wake|call me|ring me|add|set|cancel)\b", re.I)


_WEEKDAYS = [re.compile(r"\b(?:%s)\b" % x, re.I) for x in (
    "pazartesi|monday", "sal[ıi]|tuesday", "[çc]ar[şs]amba|wednesday", "per[şs]embe|thursday", "cuma|friday", "cumartesi|saturday",
            "pazar|sunday")]


_OVER = re.compile(r"\b(?!kendi\b|[şs]imdi\b|hadi\b|haydi\b|yedi\b)\w{2,}[dt][ıiuü](?:m|n|k|lar|ler|n[ıiuü]z)?\b|"
                   r"\b(?:was|were|went|did|had|last)\b", re.I)                      # "cuma maça gittik": that Friday is over


def day_of(t, said):
    """The date of the day he names in a sentence said at t; None when he names none."""
    day = datetime.datetime.fromtimestamp(t, config.TZ)
    today = (day - datetime.timedelta(days=where.still_up(t))).date()
    if re.search(r"\byar[ıi]n\b|\btomorrow\b", said, re.I):
        return today + datetime.timedelta(days=1)
    if re.search(r"\bbug[üu]n\b|\bbu (?:ak[şs]am|gece)\b|\btoday\b|\btonight\b|\bthis evening\b", said, re.I):
        return today
    n = next((n for n, rx in enumerate(_WEEKDAYS) if rx.search(said)), None)
    return None if n is None or _OVER.search(said) else today + datetime.timedelta(days=(n - today.weekday()) % 7 or 7)


def _meant(t, said):
    """Which day "tomorrow" is. 2 Jan: "what shall I do tonight?" - "go to the cinema, sir", and that was tomorrow."""
    day = day_of(t, said) if re.search(r"\byar[ıi]n\b|\btomorrow\b", said, re.I) else None
    return ", so that is on %s and on no other day" % day.strftime("%A %d %B") if day else ""


def _just_said(now):
    """What he has said about a day to come since the last reading. 2 Jan: "we go to the cinema tomorrow evening", and ten minutes later, on
    "what's on tomorrow", he heard that there was nothing."""
    return [(t, u) for t, u, _ in _worth(_said(max(_load()["read"], now - 86400))) if _AHEAD.search(u) and not AN_ORDER.search(u)
            and not life_has_it(u)][-4:]


RULE = (
    "WHAT HE TELLS YOU IN PASSING (he goes to the dentist tomorrow, he argued with a friend, he starts at the gym) you keep in mind by "
    "yourself and without a tool; it stands below in HIS LIFE from then on, and you ask him later how it went. So do not say that you "
    "noted it, and do not offer or set a reminder for it unless he asks. Asked what you have in mind about him or what you remember, "
    "name just these things, his plans first; not who he is, where he studies or what he did today. Answer as a man does who hears this "
    "from a friend: take it up, in "
    "one or two sentences.")


def _loop(ctx):
    time.sleep(40)
    while True:
        for job in (lambda: read(), lambda: ask(ctx.notify), lambda: _tidy(time.time())):
            try:
                job()
            except Exception as e:
                log("mind", "loop error:", repr(e)[:150])
        time.sleep(45)


def start(ctx):
    _change(lambda s: s.update(read=s["read"] or time.time()))            # the very first time: what was said before that is not dug up
    threading.Thread(target=_loop, args=(ctx,), daemon=True, name="mind").start()
