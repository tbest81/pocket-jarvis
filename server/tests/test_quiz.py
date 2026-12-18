"""Study quizzes: questions from his slides or a topic, one at a time, graded in code (the model never sees the
answer key), results kept for review. Fake model, no network."""
import json
import os
import sys
import types as pytypes

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis import brain, llm, registry, storage  # noqa: E402
from jarvis.skills import docs, quiz  # noqa: E402

QS = {"questions": [
    {"q": "What holds an ionic bond together?", "options": ["Shared electrons", "Electrostatic attraction",
     "Hydrogen bonds", "Metallic sea"], "answer": 1, "why": "Opposite ions attract.", "concept": "ionic bond"},
    {"q": "Broken question", "options": ["only", "two"], "answer": 0},                 # dropped: not 4 options
    {"q": "Which bond shares electrons?", "options": ["Ionic", "Covalent", "Metallic", "None"], "answer": 1,
     "why": "Covalent bonds share pairs.", "concept": "covalent bond"},
    {"q": "Electronegativity is...", "options": ["mass", "charge", "attraction for electrons", "size"],
     "answer": 2, "why": "Pull on shared electrons.", "concept": "electronegativity"}]}


@pytest.fixture
def model():
    registry.load()
    seen = {}

    def fake_call(contents, **kw):
        seen["contents"], seen["kw"] = contents, kw
        return pytypes.SimpleNamespace(text=seen.get("reply", json.dumps(QS)), candidates=[])

    saved = llm.call
    llm.call = fake_call
    storage.save(quiz.STATE, None)
    storage.save(quiz.HISTORY, [])
    docs.close()
    yield seen
    llm.call = saved
    storage.save(quiz.STATE, None)
    docs.close()


def test_a_quiz_runs_question_by_question_and_is_graded_in_code(model):
    first = brain.ask("quiz me on chemical bonds", store=False)
    assert first.startswith("3 questions on chemical bonds") and "Question 1/3" in first and "D) Metallic sea" in first
    assert "Opposite ions attract" not in first                    # no explanation before he answers
    r1 = brain.ask("b", store=False)
    assert r1.startswith("Correct.") and "Opposite ions attract." in r1 and "Question 2/3" in r1
    r2 = brain.ask("A", store=False)
    assert r2.startswith("Not quite: the answer is B) Covalent.") and "Question 3/3" in r2
    r3 = brain.ask("c)", store=False)
    assert "Quiz finished: 2/3" in r3 and "covalent bond" in r3
    h = storage.load(quiz.HISTORY, [])[-1]
    assert (h["topic"], h["score"], h["total"], h["wrong"]) == ("chemical bonds", 2, 3, ["covalent bond"])
    assert storage.load(quiz.STATE, None) is None
    assert "json" in model["kw"]["extra_config"]["response_mime_type"]


def test_a_letter_outside_a_quiz_is_an_ordinary_message(model):
    saved = llm._client
    llm._client = pytypes.SimpleNamespace(models=pytypes.SimpleNamespace(generate_content=lambda **k:
        pytypes.SimpleNamespace(text="Plan B, sir?", function_calls=None, candidates=[])))
    try:
        assert brain.ask("B", store=False) == "Plan B, sir?"
    finally:
        llm._client = saved


def test_turkish_request_gets_turkish_explanations(model):
    out = brain.ask("kimyasal bağlardan beni test et", store=False)
    assert out.startswith("3 soru, konu: kimyasal bağlardan")
    assert "in Turkish, with the English term" in model["contents"][-1]
    assert brain.ask("a", store=False).startswith("Yanlış: doğru cevap B)")


def test_quiz_from_his_slides_uses_the_document(model):
    storage.save(docs.INFO, None)
    path = docs._keep("chem_slides.pdf", b"%PDF slides")
    storage.save(docs.INFO, {"path": path, "mime": "application/pdf", "name": "chem_slides.pdf",
                             "t": __import__("time").time()})
    brain.ask("quiz me with 5 questions", store=False)
    assert len(model["contents"]) == 2 and "Use ONLY the attached document" in model["contents"][1]
    assert "5 multiple-choice" in model["contents"][1]


def test_quiz_me_with_nothing_to_quiz_on_goes_to_the_model(model):
    assert quiz._cmd_start("quiz me", quiz.START[0][0].search("quiz me")) is None


def test_stop_in_the_middle_keeps_the_partial_score(model):
    brain.ask("test me on bonds", store=False)
    brain.ask("b", store=False)
    out = brain.ask("quiz stop", store=False)
    assert out.startswith("Quiz finished: 1/1")


def test_a_bad_model_answer_gives_a_polite_message(model):
    model["reply"] = "this is not json"
    assert brain.ask("quiz me on bonds", store=False).startswith("I could not put a proper quiz together")
    assert storage.load(quiz.STATE, None) is None


def test_history_tool(model):
    brain.ask("quiz me on bonds", store=False)
    for a in ("b", "b", "c"):
        brain.ask(a, store=False)
    assert quiz.quiz_history("bond").endswith("bonds: 3/3")


def test_language_detection():
    t = lambda s: bool(quiz.TURKISH_LETTERS.search(s) or quiz.TURKISH_WORDS.search(s))
    for en in ("quiz me on chemical bonds", "test me on limits and integrals", "QUIZ ME ON PYTHON LISTS"):
        assert not t(en), en
    for tr in ("kimyasal bağlardan beni test et", "limitler hakkında quiz yap", "beni test et"):
        assert t(tr), tr


def test_quiz_me_as_the_caption_of_the_slides_starts_at_once(model):
    import base64
    r = docs._route_doc({"data_b64": base64.b64encode(b"%PDF-1.4 fake").decode(), "name": "kimya ders 2.pdf",
                         "mime": "application/pdf", "caption": "quiz me"})["reply"]
    assert r.startswith("3 questions on kimya ders 2") and "Question 1/3" in r
    assert "Use ONLY the attached document" in model["contents"][-1]


def test_an_early_stop_is_not_reported_as_a_full_result(model):
    brain.ask("quiz me on chemical bonds", store=False)
    brain.ask("b", store=False)
    assert "1/1" in brain.ask("quiz stop", store=False)
    h = quiz.quiz_history()
    assert "stopped early: answered 1 of 3" in h and "very little to judge from" in h


def test_a_quiz_on_past_mistakes(model):
    assert brain.ask("review my mistakes", store=False) == "No mistakes on record yet, sir."
    storage.save(quiz.HISTORY, [{"date": "d", "topic": "a", "score": 0, "total": 2, "wrong": ["ionic bond", "mole"]},
                                {"date": "d", "topic": "b", "score": 0, "total": 1, "wrong": ["mole"]}])
    r = brain.ask("quiz me on my mistakes", store=False)
    assert r.startswith("3 questions on mole, ionic bond") and "Question 1/3" in r
