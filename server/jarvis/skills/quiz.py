"""Study quizzes over WhatsApp: "quiz me on <topic>" makes multiple-choice questions - from the document he sent
(slides, notes) if one is open, otherwise from the topic - and asks them one at a time. He answers with a letter.

The answer key never goes back to the model and grading is done here in code, so Jarvis can neither leak the
answer nor grade wrongly. Results are kept in quiz_history.json for later review of weak topics."""
import json
import re
import time

from .. import config, llm, storage
from ..log import log

STATE = "quiz.json"
HISTORY = "quiz_history.json"
TTL = 3 * 3600                     # an unfinished quiz is forgotten after 3 hours
LETTERS = "ABCD"
# two patterns: with re.I Python lets a plain "i" match the Turkish "İ", which made every English request "Turkish"
TURKISH_LETTERS = re.compile(r"[çğıöşüÇĞİÖŞÜ]")
TURKISH_WORDS = re.compile(r"\b(?:beni|bana|test et|soru|sınav|hakkında|konusu)\b", re.I)

MAKE = """Write {n} multiple-choice exam questions for a first-year university student.
Topic: {topic}
{source}
Rules:
- Questions and options in English (his exams are in English), each with exactly 4 options.
- Test understanding, not trivia; vary the difficulty; one clearly correct option.
- "why": a short explanation (2-3 sentences) of the correct answer{why_lang}.
- "concept": the 2-4 word name of the concept being tested.
Return only JSON: {{"questions": [{{"q": "...", "options": ["...", "...", "...", "..."], "answer": 0,
"why": "...", "concept": "..."}}]}} where "answer" is the index (0-3) of the correct option."""


def _parse(text, n):
    text = re.sub(r"^```(?:json)?|```$", "", (text or "").strip(), flags=re.M).strip()
    qs = []
    for q in json.loads(text).get("questions", []):
        opts = [str(o).strip() for o in q.get("options", [])]
        ans = q.get("answer")
        if q.get("q") and len(opts) == 4 and all(opts) and isinstance(ans, int) and 0 <= ans <= 3:
            qs.append({"q": str(q["q"]).strip(), "options": opts, "answer": ans,
                       "why": str(q.get("why", "")).strip(), "concept": str(q.get("concept", "")).strip()})
    if not qs:
        raise ValueError("no usable questions")
    return qs[:n]


def _ask(st):
    q = st["questions"][st["i"]]
    head = "Question %d/%d" % (st["i"] + 1, len(st["questions"]))
    opts = "\n".join("%s) %s" % (LETTERS[k], o) for k, o in enumerate(q["options"]))
    return "%s\n%s\n%s\nAnswer with A, B, C or D." % (head, q["q"], opts)


def _active():
    st = storage.load(STATE, None)
    return st if st and time.time() - st.get("t", 0) < TTL else None


def _cmd_start(text, m):
    from . import docs
    topic = (m.group("topic") or "").strip(" .?!:") or "the attached document"
    n = int(m.groupdict().get("n") or 5)
    n = max(3, min(n, 10))
    turkish = bool(TURKISH_LETTERS.search(text) or TURKISH_WORDS.search(text))
    part = docs.current_doc_part()
    source = ("Use ONLY the attached document (his course material); cite the slide or page in 'why'."
              if part else "There is no document; use standard first-year university content.")
    if not part and topic == "the attached document":
        return None                                       # "quiz me" with nothing to quiz on: let the model ask
    prompt = MAKE.format(n=n, topic=topic, source=source,
                         why_lang=" in Turkish, with the English term in brackets after each key term"
                         if turkish else "")
    try:
        resp = llm.call([part, prompt] if part else [prompt],
                        models=config.STRONG_MODELS[:1] + config.FAST_MODELS, deadline_s=60,
                        extra_config={"response_mime_type": "application/json"})
        questions = _parse(llm.text_of(resp), n)
    except llm.LLMUnavailable:
        return "I could not reach my language model to write the quiz, sir. Try again in a minute."
    except Exception as e:
        log("quiz", "could not make a quiz:", str(e)[:150])
        return "I could not put a proper quiz together this time, sir. Try again, perhaps with a narrower topic."
    if part and topic == "the attached document":
        topic = docs.current_doc_name() or topic
    st = {"topic": topic, "questions": questions, "i": 0, "score": 0, "wrong": [], "t": time.time(),
          "turkish": turkish}
    storage.save(STATE, st)
    intro = ("%d soru, konu: %s. 'quiz stop' ile bitirebilirsin.\n\n" if turkish
             else "%d questions on %s. Say 'quiz stop' to end.\n\n") % (len(questions), topic)
    return intro + _ask(st)


def _cmd_answer(text, m):
    st = _active()
    if not st:
        return None                                       # not in a quiz: an ordinary message
    q = st["questions"][st["i"]]
    pick = LETTERS.index(m.group("letter").upper())
    right = pick == q["answer"]
    if right:
        st["score"] += 1
        verdict = "Correct." if not st["turkish"] else "Doğru."
    else:
        st["wrong"].append(q["concept"] or q["q"][:60])
        verdict = ("Not quite: the answer is %s) %s." if not st["turkish"] else "Yanlış: doğru cevap %s) %s.") % (
            LETTERS[q["answer"]], q["options"][q["answer"]])
    out = verdict + ("\n" + q["why"] if q["why"] else "")
    st["i"] += 1
    st["t"] = time.time()
    if st["i"] < len(st["questions"]):
        storage.save(STATE, st)
        return out + "\n\n" + _ask(st)
    return out + "\n\n" + _finish(st)


def _finish(st):
    storage.save(STATE, None)
    hist = storage.load(HISTORY, [])
    hist.append({"date": time.strftime("%Y-%m-%d"), "topic": st["topic"], "score": st["score"],
                 "total": len(st["questions"]), "planned": st.get("planned", len(st["questions"])),
                 "wrong": st["wrong"]})
    storage.save(HISTORY, hist[-500:])
    done = "%d/%d" % (st["score"], len(st["questions"]))
    if st["turkish"]:
        tail = ("Tekrar etmen gerekenler: " + ", ".join(st["wrong"])) if st["wrong"] else "Hepsi doğru, harika."
        return "Quiz bitti: %s. %s" % (done, tail)
    tail = ("Worth reviewing: " + ", ".join(st["wrong"])) if st["wrong"] else "All correct, well done, sir."
    return "Quiz finished: %s. %s" % (done, tail)


def _cmd_stop(text, m):
    st = _active()
    if not st:
        return None
    st["planned"] = len(st["questions"])
    st["questions"] = st["questions"][:st["i"]] or st["questions"][:1]
    if st["i"] == 0:
        storage.save(STATE, None)
        return "Quiz cancelled, sir."
    return _finish(st)


def _cmd_mistakes(text, m):
    """A quiz on the concepts he got wrong before (newest first): the useful part of flashcards, nothing to maintain."""
    wrong = []
    for h in reversed(storage.load(HISTORY, [])):
        wrong += [w for w in h["wrong"] if w not in wrong]
    if not wrong:
        return "Hiç yanlışın kayıtlı değil henüz." if TURKISH_LETTERS.search(text) else "No mistakes on record yet, sir."
    topic = ", ".join(wrong[:8])
    fake = re.match(r"(?P<topic>.*)", topic)
    return _cmd_start(text, fake)


def quiz_history(topic: str = "") -> str:
    """His past quiz results (date, topic, score, concepts he got wrong). Use when he asks how his studying or
    quizzes are going or what he should review."""
    hist = storage.load(HISTORY, [])
    if topic:
        hist = [h for h in hist if topic.lower() in h["topic"].lower()]
    if not hist:
        return "No quiz results yet."
    def line(h):
        planned = h.get("planned", h["total"])
        early = " (stopped early: answered %d of %d)" % (h["total"], planned) if planned > h["total"] else ""
        wrong = (" - wrong: " + ", ".join(h["wrong"])) if h["wrong"] else ""
        return "%s %s: %d/%d%s%s" % (h["date"], h["topic"], h["score"], h["total"], early, wrong)
    answered = sum(h["total"] for h in hist)
    head = "%d quizzes, %d questions answered in total.%s\n" % (
        len(hist), answered, " That is very little to judge from; say so plainly, no praise." if answered < 10 else "")
    return head + "\n".join(line(h) for h in hist[-20:])


TOOLS = [quiz_history]
READS = {"quiz_history"}
RULE = ("QUIZ: he starts a study quiz by writing \"quiz me on <topic>\"; it is run by commands, not by you. If he "
        "asks for a quiz in other words, tell him to write \"quiz me on <topic>\" (with his slides sent first if "
        "he wants it from them).")
START = [
    (re.compile(r"^\W*(?:jarvis\W+)?(?:quiz me|test me|make (?:me )?a quiz|beni test et|quiz yap)"
                r"(?:\s+with\s+(?P<n>\d{1,2})\s+questions)?(?:\s+(?:on|about|from|hakkında|konusunda))?"
                r"(?P<topic>[^\n]*)$", re.I), _cmd_start),
    (re.compile(r"^\W*(?P<topic>[^\n]{3,80}?)\s+(?:beni test et|quiz yap)\W*$", re.I), _cmd_start),   # Turkish order
]
COMMANDS = [
    (re.compile(r"^\W*(?:quiz me on my mistakes|review my mistakes|hatalarımdan (?:beni )?test et|"
                r"yanlışlarımdan (?:beni )?test et)\W*$", re.I), _cmd_mistakes),
    *START,
    (re.compile(r"^\W*(?P<letter>[a-dA-D])\W*$"), _cmd_answer),
    (re.compile(r"^\W*(?:quiz\s+(?:stop|end|bitir|dur)|stop\s+(?:the\s+)?quiz|end\s+(?:the\s+)?quiz|quizi bitir)\W*$",
                re.I), _cmd_stop),
]
