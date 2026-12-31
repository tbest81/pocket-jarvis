""""Give me an update", "bana özet geç": a short round of what matters now, as a butler who stands beside him would give it.

The facts are collected by code. A model only puts them into words, and a number that is in no fact is never said: then, and when the
model is slow, the code's own sentences are used. Every sentence is about one thing and names it, because the laptop shows a scene for
each (laptop/scene.py)."""
import concurrent.futures
import datetime
import re
import time

from .. import brain, config, llm
from ..log import log

FACTS_WAIT = 3.0                 # seconds for all facts together; what comes later is left out
WORDS_WAIT = 7.0
ASK = """You are Jarvis, his butler. You stand beside him and he has asked for an update. Say it aloud in %s, as a person would who has
known him for years: warm, dry, to the point.
At most 6 short sentences. Each sentence is about ONE thing and names it: his trades, his exam, the weather, his mail, a task. The most
important comes first; leave out what does not matter now. Use only the facts below and keep every number as it is. No list, no heading,
no advice to buy or sell. Say "sir" once. End with one dry remark that rests on a fact, or with a question that offers one of these and
nothing else: to read him the mails, to quiz him for the exam, to remind him of a task.
It is %s.
Facts:
%s"""
_pool = concurrent.futures.ThreadPoolExecutor(max_workers=6, thread_name_prefix="update")


def _n(v):
    return ("%.2f" % abs(v)).rstrip("0").rstrip(".")


def _trades():
    from . import bingx
    got = bingx.status()
    if not got:
        return None
    rows = got.get("positions") or []
    if not rows:
        return "No trade is open.", "Açık işlem yok."
    total = sum(p.get("pnl") or 0 for p in rows)
    rows = sorted(rows, key=lambda p: -abs(p.get("pnl") or 0))
    each = [(str(p.get("symbol", "")).split("-")[0], p.get("pnl_pct") or 0) for p in rows[:3]]
    return ("%d trade%s open, together %s dollars %s: %s." % (
                len(rows), " is" if len(rows) == 1 else "s are", _n(total), "up" if total >= 0 else "down",
                ", ".join("%s %s percent %s" % (s, _n(v), "up" if v >= 0 else "down") for s, v in each)),
            "%d işlem açık, toplam %s dolar %s: %s." % (
                len(rows), _n(total), "kârda" if total >= 0 else "zararda",
                ", ".join("%s yüzde %s %s" % (s, _n(v), "kârda" if v >= 0 else "zararda") for s, v in each)))


def _exam():
    from . import activity, school
    exams = school.upcoming(True)
    if not exams:
        return None
    name, days = exams[0]["title"], exams[0]["days"]
    studied, more = activity.totals(activity.spans()).get("study", 0) / 3600, ("", "")
    if studied >= .25:
        h = _n(round(studied, 1))
        more = " You have studied %s hours at the laptop today." % h, " Bugün laptopta %s saat çalıştınız." % h
    if days == 0:
        return "The exam %s is today." % name + more[0], "%s sınavı bugün." % name + more[1]
    return ("The next exam is %s, in %d day%s." % (name, days, "" if days == 1 else "s") + more[0],
            "Sıradaki sınav %s, %d gün kaldı." % (name, days) + more[1])


def _tasks():
    from . import reminders, school
    soon = [e for e in school.upcoming(False) if e["days"] <= 2]
    names = [e["title"] for e in soon] + [t["text"] for t in reminders.open_tasks()]
    if not names:
        return None
    return "Open tasks: %s." % "; ".join(n[:80] for n in names[:3]), "Yapılacaklar: %s." % "; ".join(n[:80] for n in names[:3])


def _weather():
    from . import window
    got = window.outside()
    if not got:
        return None
    return ("The weather outside: %d degrees, %s, rain chance %d percent today." % got,
            "Hava dışarıda %d derece, bugün yağmur ihtimali yüzde %d." % (got[0], got[2]))


def _mail():
    from . import mail
    n = mail.unread()                                             # what is written in them has no place in this prompt
    if n >= mail.MOST:
        return "More than %d unread mails." % (n - 1), "%d'dan fazla okunmamış mail var." % (n - 1)
    return ("%d unread mail%s." % (n, "" if n == 1 else "s"), "%d okunmamış mail var." % n) if n else None


SOURCES = (_trades, _exam, _tasks, _weather, _mail)


def facts():
    """[(English, Turkish)] in the order of SOURCES; what fails or takes too long is left out."""
    end, jobs, out = time.time() + FACTS_WAIT, [_pool.submit(f) for f in SOURCES], []
    for f, job in zip(SOURCES, jobs):
        try:
            got = job.result(timeout=max(.05, end - time.time()))
        except Exception as e:
            log("update", "%s left out: %s" % (f.__name__, str(e)[:80] or type(e).__name__))
            got = None
        if got:
            out.append(got)
    return out


def _numbers(text):
    return [float(x.replace(",", ".")) for x in re.findall(r"\d+(?:[.,]\d+)?", text)]


def _true(reply, known):
    """Is every number of the reply a number of the facts, or that one rounded?"""
    have = _numbers(known)
    return all(any(abs(x - y) < .051 or x == round(y) for y in have) for x in _numbers(reply))


# 31 Dec, the first one he heard: "You have 9 unread mails. Shall I clear your inbox?" He cannot do that, and must not
_NO_OFFER = re.compile(r"\b(?:clear|clean|delete|empty|archive|tidy|sort|answer|reply|respond|send|close|sell|buy|order|book|cancel|sil\w*|"
                       r"temizle\w*|bo[şs]alt\w*|yan[ıi]tla\w*|cevapla\w*|g[öo]nder\w*|kapat\w*|sat\w*|al[ıa]y[ıi]m)\b", re.I)


def _honest(said):
    """Without a last question that offers what he cannot or may not do."""
    parts = re.split(r"(?<=[.!?])\s+", said)
    return " ".join(parts[:-1]) if len(parts) > 1 and parts[-1].endswith("?") and _NO_OFFER.search(parts[-1]) else said


def _spoken(rows, turkish):
    """The facts in the code's own words."""
    if not rows:
        return "Şu an elimde yeni bir şey yok, sir." if turkish else "Nothing new at the moment, sir."
    return ("Sir, " if turkish else "Here is where things stand, sir. ") + " ".join(r[turkish] for r in rows)


def _cmd_update(text, m):
    from . import errand
    if errand._now[0]:
        return None                                               # a job runs in his browser: he asks about that one, the model tells it
    turkish = brain.in_turkish(text)
    rows = facts()
    now = datetime.datetime.now(config.TZ).strftime("%A %H:%M")
    known = "\n".join("- " + r[0] for r in rows)
    if rows:
        try:
            said = llm.text_of(llm.call([ASK % ("Turkish" if turkish else "English", now, known)], models=llm.quick(config.FAST_MODELS),
                                        deadline_s=WORDS_WAIT, hedge_after=2.0))
            said = _honest(" ".join(re.sub(r"[*#_]+", "", said).split()))
            if 20 < len(said) <= 640 and _true(said, known + " " + now) and brain.in_turkish(said) == turkish:
                return said if re.search(r"\bsir\b", said, re.I) else said.rstrip(" .") + ", sir."
            log("update", "the model's words are not used:", said[:200])
        except (llm.LLMUnavailable, llm.LLMBadRequest) as e:
            log("update", "without the model:", str(e)[:100])
    return _spoken(rows, turkish)


UPDATE = re.compile(
    r"^\W*(?:(?:hey |ok |okay )?jarvis\W+)?(?:(?:can|could) you )?(?:please )?"
    r"(?:(?:give|get) me (?:an?|the) (?:quick |short )?(?:update|briefing|status report)|(?:update|brief) me|catch me up|"
    r"what(?:'s| is| has|’s)? (?:new|happening|going on)(?: today| now)?|what did i miss|how (?:does|is) my day(?: look(?:ing)?)?|"
    r"(?:bana )?(?:bir |k[ıi]sa bir |k[ıi]saca )?(?:[öo]zet ge[çc]\w*|brifing ver\w*|durumu [öo]zetle\w*)|"
    r"(?:son )?durum(?:lar)? (?:ne|nedir|nas[ıi]l)|(?:bug[üu]n )?neler (?:oldu|oluyor|var)|ne ka[çc][ıi]rd[ıi]m|"
    r"g[üu]n[üu]m nas[ıi]l(?: ge[çc]iyor| g[öo]r[üu]n[üu]yor)?)(?:\W+(?:please|l[üu]tfen|jarvis|sir|bana))*\W*$", re.I)
COMMANDS = [(UPDATE, _cmd_update)]
