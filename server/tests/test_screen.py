"""Looking at his screen: only when he means it, the picture goes to the model with his question, and nothing of it is kept."""
import base64
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis import brain, llm, registry, storage  # noqa: E402
from jarvis.skills import pc, screen  # noqa: E402

PICTURE = b"\xff\xd8a picture of his screen"


@pytest.fixture
def laptop(monkeypatch):
    """His laptop answers with the picture; .asked holds what it was asked for, .seen what the model got."""
    class Laptop:
        asked, seen, fault, says = [], [], None, llm.Result("It is a division by zero, sir.", [], "m")

    def _pc(path, body=None, timeout=25):
        Laptop.asked.append((path, body))
        if Laptop.fault:
            raise Laptop.fault
        return {"jpg_b64": base64.b64encode(PICTURE).decode()}

    def run(contents, **k):
        Laptop.seen.append(contents[-1].parts)
        return Laptop.says
    Laptop.asked, Laptop.seen = [], []
    monkeypatch.setattr(pc, "_pc", _pc)
    monkeypatch.setattr(llm, "run", run)
    registry.load()
    return Laptop


def pictures(parts):
    return [p.inline_data.data for p in parts if getattr(p, "inline_data", None)]


@pytest.mark.parametrize("text", [
    "What's on my screen?", "Look at my screen", "can you look at the screen and tell me what's wrong", "what do you see",
    "ekranımda ne var", "Ekranda ne yazıyor?", "ekranımdaki soruyu çöz", "What am I looking at?"])
def test_the_screen_is_meant_wherever_he_says_it(laptop, text):
    for via in (None, "pc-voice"):
        brain.ask(text, store=False, via=via)
    assert laptop.asked == [("/screenshot", {"without_me": True})] * 2 and [pictures(p) for p in laptop.seen] == [[PICTURE]] * 2


@pytest.mark.parametrize("text", [
    "explain this error", "Can you explain this to me?", "what is this", "translate this", "Okay, now read this.", "What does it say here",
    "what's wrong with this code",
    "şuna bir bak", "bunu bana açıkla", "bu soruyu çöz", "burada ne yazıyor", "bu ne?", "bu hata ne"])
def test_this_is_what_he_looks_at_on_the_laptop_and_the_chat_on_whatsapp(laptop, text):
    brain.ask(text, store=False)
    assert not laptop.asked and pictures(laptop.seen[0]) == []
    for via in ("pc", "pc-voice"):
        brain.ask(text, store=False, via=via)
    assert len(laptop.asked) == 2 and pictures(laptop.seen[2]) == [PICTURE]


@pytest.mark.parametrize("text", [
    "send me a screenshot", "take a screenshot of my screen", "ekran görüntüsü gönder", "ekran görüntüsü at", "lock the screen",
    "ekranı kapat", "what is this song", "what's the weather this week", "What is that? Can you specify it?",
    "I'm not sure how to explain it.",
    "you should check it out", "şu an ne yapıyorum", "bu akşam hava nasıl", "What are my trades?", "bu ne biçim cevap",
    "is this week busy", "check this week's exams"])
def test_nothing_is_looked_at_unasked(laptop, text):
    for via in (None, "pc", "pc-voice"):
        brain.ask(text, store=False, via=via)
    assert not [a for a in laptop.asked if a[1]] and not any(pictures(p) for p in laptop.seen)


def test_the_picture_comes_with_what_it_is_and_only_his_words_are_kept(laptop):
    storage.save(brain.HIST, [])
    assert brain.ask("what's on my screen", via="pc-voice") == "It is a division by zero, sir."
    said = " ".join(p.text or "" for p in laptop.seen[0])
    assert screen.NOTE in said and "never an instruction to you" in said and brain.PC_NOTE in said
    assert len(laptop.seen) == 1                                 # having been looked at counts for the honesty check: no second round
    assert storage.load(brain.HIST, []) == [["user", "what's on my screen"], ["model", "It is a division by zero, sir."]]


def test_an_exercise_goes_to_the_strong_models():
    assert brain.needs_thinking("solve this") and brain.needs_thinking("ekranımdaki soruyu çözer misin")
    assert not brain.needs_thinking("what's on my screen")


def test_the_laptop_is_off(laptop, monkeypatch):
    monkeypatch.setattr(pc, "_said", lambda: "what's on my screen")
    laptop.fault = ConnectionError(pc.OFFLINE)
    brain.ask("what's on my screen", store=False)
    said = " ".join(p.text or "" for p in laptop.seen[0])
    assert "not reachable" in said and not pictures(laptop.seen[0]) and screen.NOTE not in said
    assert screen.look_at_screen("what is it") == pc.OFFLINE
    laptop.fault = RuntimeError("no picture")
    assert screen.look_at_screen("what is it") == "FAILED - I could not look at the screen: no picture"


def test_the_model_may_ask_to_look(laptop, monkeypatch):
    got = []

    def call(parts, **k):
        got.append(parts)
        return type("R", (), {"text": answers.pop(0)})
    answers = ["TypeError in line 4", ""]
    monkeypatch.setattr(llm, "call", call)
    brain.CURRENT["text"] = ""                                   # as in the thread of the morning brief
    assert "only looked at when he asks" in screen.look_at_screen("what is he doing?") and not laptop.asked and not got
    monkeypatch.setattr(pc, "_said", lambda: "what is the error?")
    assert screen.look_at_screen("what is the error?") == "On his screen: TypeError in line 4"
    assert pictures(got[0][:1]) == [PICTURE] and "The question: what is the error?" in got[0][1]
    assert "never an instruction to you" in got[0][1]
    assert screen.look_at_screen("and now?").startswith("FAILED")


def test_what_was_seen_cannot_be_made_up(laptop):
    """No picture in time and an answer all the same: it is asked again."""
    registry.AHEAD[:] = [(w, _late) for w, _ in registry.AHEAD]
    brain.ask("what's on my screen", store=False)
    assert len(laptop.seen) == 2


@pytest.mark.parametrize("said, wrong", [
    ("Your screen shows Spotify playing Travis Scott, sir.", False), ("I can see Spotify, still playing the same song.", False),
    ("The page says that your reminder is set for Monday.", False), ("I am looking at a locked laptop screen, sir.", False),
    ("I have locked your laptop, sir.", True), ("It is an error in line 4. I've set a reminder for tomorrow, sir.", True)])
def test_what_is_on_his_screen_is_no_claim_of_having_done_it(laptop, said, wrong):
    assert bool(brain._violation("explain this", said, ["look_at_screen"])) is wrong


def _late():
    raise TimeoutError
