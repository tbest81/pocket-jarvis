"""His exam coach: what there is to learn for each exam, what of it is done, and what belongs to today.

The exams and their dates are in school.py. Here are their topics, which he names once ("the exam is on thermodynamics, acids and redox")
or which come out of a list he sends. He says in passing what he has finished ("asitleri bitirdim"), and in the evening, in the two weeks
before an exam, he is asked once, in the same message that tells him how his day at the laptop was (activity.py). No marks, no reproach:
what is left is spread over the days that are left, and the day before the exam nothing new is begun."""
import math
import re
import time

from .. import config, storage
from . import manners

STATE, ASKED = "coach.json", "coach_asked.json"
NEAR = 14                                       # days before the exam in which he is asked in the evening
MOST, LONGEST = 60, 80                          # topics of one exam, and letters of one
KEPT = 60 * 86400


def _load():
    return storage.load(STATE, {})


def _exams():
    from . import school
    return [e for e in school.upcoming(True) if not school.over(e)]


def _newest(rows):
    return max((max(r["done"] or 0, r.get("at") or 0) for r in rows), default=0)


def _topics(e, st=None):
    """(its topics, the exam they were taken over from or None). The written part two days after the one at the computer, and the final
    after the mid-term, do not begin at nothing: he stands where he stood in that course."""
    from . import school
    st, mine = _load() if st is None else st, school.subjects(e["title"])
    if st.get(e["title"]) or not mine:
        return st.get(e["title"], []), None
    others = [t for t in st if st[t] and mine & school.subjects(t)]
    old = max(others, key=lambda t: _newest(st[t]), default=None)
    return ([dict(r) for r in st[old]], old) if old else ([], None)


KINDS = {"exam", "midte", "final", "sinav", "next", "test", "writt", "oral"}      # which of the exams in a subject


def _words(name):
    from . import school
    return manners.stems(re.sub(r"\bmid[- ]terms?\b|\bvize\w*|\bara s[ıi]nav\w*", "midterm", str(name), flags=re.I)) | {
        "@" + x for x in school.subjects(str(name))}


def _find(name):
    """The exam he means: by its words, or the next one. "Chemistry final" is not the chemistry mid-term, although that comes first."""
    rows, want = _exams(), _words(name)
    if not rows:
        return None
    subject = want - KINDS
    best = max(rows, key=lambda e: (len(subject & _words(e["title"])), len(want & _words(e["title"])), -e["days"]))
    return best if not subject or subject & _words(best["title"]) else None


def _which(name, topics):
    """(the exam these topics belong to, or None, what the model is told then). "Redoksu bitirdim" with calculus as the next exam must not
    land there: where he names none and it stands in no list yet, the model says which one it is."""
    rows, st = _exams(), _load()
    if not rows:
        return None, LATER
    if _words(name) - KINDS:
        e = _find(name)
        return e, None if e else NONE % _names(rows)
    known = [e for e in rows if any(_same(x, r["name"]) for x in topics for r in _topics(e, st)[0])]
    if known or len(rows) == 1:
        return (known or rows)[0], None
    return None, ("Which exam is that for? Call this again with exam= one of these, by what you know of the subject: %s. Ask him only "
                  "if it could be any of them." % _names(rows))


def _split(topics):
    out = [" ".join(re.sub(r"[*_`<>\[\]{}|]", " ", x).split()).strip(" .-")[:LONGEST] for x in re.split(r"[;\n]+|,(?!\d)", str(topics))]
    return [x for x in out if len(x) > 1]


def _same(a, b):
    x, y = manners.stems(a), manners.stems(b)
    return a.lower() == b.lower() or bool(x and y) and (x <= y or y <= x)


def _change(e, fn):
    """fn(the topics of this exam, those of the other exams of the course). What belongs to an exam that is over is kept for two months, and
    the next one of the course goes on from it; beside one that is still ahead it has a list of its own."""
    from . import school
    with storage.lock(STATE):
        st, alive = _load(), {x["title"] for x in _exams()} | {e["title"]}
        rows, old = _topics(e, st)
        st[e["title"]] = rows = [] if old in alive else rows
        mine = school.subjects(e["title"])
        fn(rows, [v for k, v in st.items() if k != e["title"] and mine & school.subjects(k)])
        storage.save(STATE, {k: v for k, v in st.items() if k in alive or time.time() - _newest(v) < KEPT})


LATER = ("There is no exam ahead among his dates, so there is nothing to note it for. Take it as news and answer to it; if he does have "
         "an exam, "
         "ask for its day.")
NONE = ("Nothing was noted: none of his exams is called that. They are: %s. If he means one of these (\"kimya\" is Chemistry), call this "
        "again with that name; else answer to what he said and ask him on which day that exam is, then it can be added with add_date.")


def _names(rows):
    return "; ".join("%s (%s)" % (e["title"], _days(e)) for e in rows[:6])


def exam_topics(exam: str, topics: str) -> str:
    """What he has to learn for an exam: when he names its topics or chapters, or you have read them in a list he sent. exam: its name,
    also when only the topics tell you which one it is. topics: separated by commas, in the order in which they are taught, short, in his
    words."""
    new = _split(topics)
    if not new:
        return "Error: name the topics."
    e, why = _which(exam, new)
    if not e:
        return why

    def add(rows, others):
        for x in new:
            hit = next((r for r in rows if _same(x, r["name"])), None)
            if hit:
                hit["listed"] = True
            elif len(rows) < MOST:
                had = next((r for o in others for r in o if r["name"].lower() == x.lower()), {})
                rows.append({"name": x, "done": had.get("done"), "again": had.get("again", False), "listed": True, "at": time.time()})
    _change(e, add)
    return "Noted for %s. %s" % (e["title"], _plan(e))


def studied(topics: str, exam: str = "", again: bool = False) -> str:
    """He has finished or understood topics for an exam, also when he only says it in passing ("asitleri bitirdim", "did two hours of
    redox, got it"). topics: separated by commas. exam: its name, also when only the topic tells you which one it is. again: true when he
    did it but it does not sit yet or he wants to repeat it ("I still don't get buffers")."""
    done = _split(topics)
    if not done:
        return "Error: name the topics."
    e, why = _which(exam, done)
    if not e:
        return why

    def mark(rows, others):
        for x in done:
            hit = next((r for r in rows if r["name"].lower() == x.lower()), None) or next((r for r in rows if _same(x, r["name"])), None)
            if not hit:
                hit = {"name": x, "done": None, "again": False}
                rows.append(hit)
            for r in [hit] + [r for o in others for r in o if r["name"].lower() == x.lower()]:      # the same topic in the next exam
                r.update(done=time.time(), again=bool(again))
    _change(e, mark)
    return "Noted for %s. %s" % (e["title"], _plan(e))


def exam_plan(exam: str = "") -> str:
    """What is left to learn for an exam and what of it belongs to today. Use when he asks what he should study, how far he is or whether he
    will make it. exam: its name, empty = the next one."""
    e = _find(exam)
    if not e:
        rows = _exams()
        return "None of his exams is called that. They are: %s." % _names(rows) if rows else "There is no exam among his dates."
    return _plan(e)


def _days(e):
    return "today" if not e["days"] else "tomorrow" if e["days"] == 1 else "in %d days" % e["days"]


def share(e, now=None):
    """(the topics of today, all that are left). The last day before the exam is for repeating."""
    rows, now = _topics(e)[0], now or time.time()
    left = [r for r in rows if not r["done"]] + [r for r in rows if r["done"] and r["again"]]
    days = max(1, e["days"] - 1)
    fresh = [r for r in rows if r["done"] and config.his_day(r["done"]) == config.his_day(now)]
    n = max(0, math.ceil((len(left) + len(fresh)) / days) - len(fresh))
    return left[:n], left


TAKEN_OVER = " These are the topics of %s in the same course; if this one covers more, he can name it."


def _plan(e):
    (rows, old), (today, left) = _topics(e), share(e)
    if not rows:
        return ("%s is %s. You do not know its topics yet: ask him once for them, he can also send a photo or a PDF of the list." % (
            e["title"], _days(e)))
    names = lambda some: ", ".join(r["name"] + (" (again)" if r["again"] else "") for r in some)  # noqa: E731
    done = [r["name"] for r in rows if r["done"] and not r["again"]]
    out = "%s is %s.%s Done %d of %d%s." % (e["title"], _days(e), TAKEN_OVER % old if old else "", len(done), len(rows),
                                             ": " + ", ".join(done) if done else "")
    if not any(r.get("listed") for r in rows):                       # he has said what he finished, never what there is
        again = names([r for r in rows if r["again"]])
        told = "; ".join(x for x in ("finished " + ", ".join(done) if done else "", "to repeat " + again if again else "") if x)
        return ("%s is %s.%s What he told you so far: %s. What else it covers you do not know; when he asks what to study, ask him once "
                "for the topics (a photo or a PDF of the list will do)." % (e["title"], _days(e), TAKEN_OVER % old if old else "", told))
    if not left:
        return out + " Nothing new is left: now old exam questions and repeating."
    if e["days"] <= 1:
        return "%s Not done: %s. It is too late to begin all of it: the most important one or two, old questions, and an early night." % (
            out, names(left))
    return out + (" For today: %s." % names(today) if today else " Today's share is done.") + (
        " After that: %s." % names([r for r in left if r not in today]) if len(left) > len(today) else "")


def question(now=None):
    """What he is asked in the evening. "" when no exam is near or he has told it today already."""
    from . import school
    now = now or time.time()
    e = next(iter(_exams()), None)
    if not e or not 1 <= e["days"] <= NEAR or manners.unwanted("exam", e["title"]):
        return ""
    if e["days"] > 2 and any(x["days"] == 0 for x in school.upcoming(True)):
        return ""                                                    # he had one today: the evening is his
    tr, (today, _) = manners.in_turkish(), share(e, now)
    if e["days"] == 1:
        return ("Yarın %s efendim. Bu saatten sonra yeni konu açmayın, iyi bir uyku daha çok puan getirir." if tr else
                "Tomorrow is %s, sir. Begin nothing new tonight; a good night's sleep is worth more marks.") % e["title"]
    told = max((r["done"] for r in _topics(e)[0] if r["done"]), default=0)
    asked = [t for t in storage.load(ASKED, {}).get(e["title"], []) if t > told]
    if told and config.his_day(told) == config.his_day(now) or len(asked) >= 2 and now - asked[-1] < 2.5 * 86400:
        return ""                                                    # told already, or left without an answer twice: then not every evening
    when = ("%s: %d gün kaldı efendim." if tr else "%s is in %d days, sir.") % (e["title"], e["days"])
    nxt = (" Sırada %s var." if tr else " Next would be %s.") % today[0]["name"] if today else ""
    return "%s%s %s" % (when, nxt, "Bugün neyi bitirdiniz?" if tr else "What did you get done today?")


def has_asked(now):
    """The evening's question went out."""
    e = next(iter(_exams()), None)
    if e and e["days"] > 1:
        with storage.lock(ASKED):
            st = {k: v for k, v in storage.load(ASKED, {}).items() if v and now - v[-1] < 30 * 86400}
            st[e["title"]] = (st.get(e["title"], []) + [now])[-10:]
            storage.save(ASKED, st)


def in_short(now):
    """For HIS LIFE. An exam without topics stands under AHEAD alone: "ask him for them" in every talk would be nagging."""
    rows, ahead = _exams(), {e["title"] for e in _exams()}
    out = [_plan(e) for e in rows[:3] if e["days"] <= 30 and _topics(e)[0] and _topics(e)[1] not in ahead]
    return "Studying: %s" % " ".join(out) if out else ""


TOOLS = [exam_topics, studied, exam_plan]
READS = {"exam_plan"}
_STUDY = re.compile(r"\bwhat (?:should|do|shall|can) i (?:study|learn|revise)|\bstudy plan\b|\bhow far am i\b|\b(?:ne|hangi "
                    r"konu\w*|neye|neyi) "
                    r"(?:[çc]al[ıi][şs])|\b[çc]al[ıi][şs]ma plan\w*", re.I)
AHEAD = [(lambda text: bool(_STUDY.search(text)), exam_plan)]
CLAIMS = [(re.compile(r"\b(?:marked|noted|crossed|ticked)\b[^.!?\n]*\b(?:done|finished|completed|learned|off)\b|"
                      r"\b(?:bitti|bitmi[şs]|tamam) olarak (?:i[şs]aretledim|not ettim|kaydettim)\b", re.I),
           {"studied", "exam_topics", "complete_task", "bought"})]
RULE = (
    "EXAM COACH: you help him through his exams like a calm older student. What an exam covers goes into exam_topics, what he has "
    "finished or did not get into studied, at once, also when he only mentions it. Asked what to study, take exam_plan: name one or "
    "two things for now and how to go about them, never the whole list. He learns best with old exam questions. Late at night send him "
    "to bed rather than into a new topic. Do not nag and do not bring it up while he talks about something else. But when he says that "
    "he does not feel like studying and "
    "an exam is less than two weeks away, do not simply let him off: say how many days are left and one small piece that is done in "
    "twenty minutes, and then leave it to him (\"Kimyaya 7 gün var, sir. Yirmi dakika buffer, sonra serbestsiniz.\").")
