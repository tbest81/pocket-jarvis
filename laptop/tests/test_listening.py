"""When the laptop listens on without "hey jarvis", and what it does with sentences nobody said. 30 Dec: after "pause" he went on
listening, and the last second of the song became "can you find the lyrics for the song ...?", which he then answered aloud."""
import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_app_cleanup import APP, load  # noqa: E402


@pytest.fixture
def m(request):
    app = load(os.path.join(APP, "jarvis_app.py"), "app_listening_" + request.node.name[:40].replace("[", "_"))
    app.spoken, app.done, app.playing = [], {}, False
    app.say = app.spoken.append
    app.recent = lambda text: None
    app.think = lambda text, spoken=False: "Fine, sir." if "lira" not in text else "Which one, sir?"
    app.talk.note = lambda command, reply: reply
    app.lc.handle = lambda text: app.done.get(text)
    app.lc.music_on = lambda reply="": app.asked_about.append(reply) or app.playing
    app.asked_about = []
    app.STATE.update(listening=True, busy=False, follow=False, asked=False, ui="idle")
    return app


@pytest.mark.parametrize("command, reply, listens", [
    ("pause", "Paused.", False), ("volume 50%", "Volume 50 percent.", False), ("open youtube", "Opening youtube.", False),
    ("play x", "I found nothing for x.", True), ("play", "What should I play?", True),       # it failed, or he is asked something
    ("how is it going", None, True), ("what is the lira", None, True)])                      # an answer of the server: a talk
def test_what_is_done_here_ends_the_talk(m, command, reply, listens):
    m.done[command] = reply
    m._carry_out(command, None)
    assert m.STATE["follow"] is listens and bool(m.STATE["follow_until"]) is listens
    assert m.asked_about == [reply or ""]                       # local_commands has to know of "Paused." in any case


def test_neither_music_nor_a_goodbye_leaves_him_listening(m):
    m.playing = True
    m._carry_out("how is it going", None)
    assert not m.STATE["follow"]
    m.playing = False
    m._carry_out("okay thank you", "Anytime, sir.")
    assert not m.STATE["follow"] and m.spoken[-1] == "Anytime, sir."


@pytest.mark.parametrize("called, text, seconds, made_up", [
    (False, "can you find the lyrics for the song X Y Z?", 1.7, True), (False, "I'll see you in the next video.", 1.6, True),
    (True, "can you find the lyrics for the song X Y Z?", 1.7, True), (True, "I'll see you in the next video.", 1.6, False),
    (False, "Please let me know in the comments below if you want more", 2.5, True), (True, "pause.", 1.8, False),
    (True, "volume 50%.", 2.6, False), (True, "play Uzi dene.", 2.5, False), (False, "Okay, let's do it.", 1.3, False),
    (False, "what is the price of bitcoin right now", 3.4, False), (False, "can you find the lyrics for the song X Y Z?", 3.6, False)])
def test_a_sentence_that_does_not_fit_into_the_recording_was_not_said(m, monkeypatch, called, text, seconds, made_up):
    monkeypatch.setattr(m, "transcribe", lambda audio, wake=False: "Jarvis, " + text)
    monkeypatch.setattr(m.audio_mod, "with_wake", lambda audio: audio)
    heard = m._understood(np.full(int(seconds * m.SR), .1, dtype="float32"), 1 if called else 3, called)
    if made_up:
        assert heard is None and m.STATE["ui"] == "idle"
    else:
        assert heard[0].lower().startswith(text.lower()[:8])
