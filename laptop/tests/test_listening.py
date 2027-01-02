"""When the laptop listens on without "hey jarvis", and what it does with sentences nobody said. 30 Dec: after "pause" he went on
listening, and the last second of the song became "can you find the lyrics for the song ...?", which he then answered aloud."""
import os
import sys
import threading
import time
import types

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


def test_after_scrolling_he_can_go_on_without_a_call(m, monkeypatch):
    """"Scroll down" ... "more" ... "next tab": two words are enough then, and nothing is said aloud."""
    m.done["scroll down"] = "Down."
    monkeypatch.setattr(m.lc.browser, "goes_on", lambda reply: reply == "Down.")
    m._carry_out("scroll down", None)
    assert m.STATE["follow"] and not m.spoken
    for text, taken in (("Next tab.", True), ("sekmeyi kapat", True), ("Okay great.", False)):
        monkeypatch.setattr(m, "transcribe", lambda audio, wake=False, text=text: text)
        assert bool(m._understood(np.full(2 * m.SR, .1, dtype="float32"), 3, False)) is taken, text


def test_neither_music_nor_a_goodbye_leaves_him_listening(m):
    m.playing = True
    m._carry_out("how is it going", None)
    assert not m.STATE["follow"]
    m.playing = False
    m._carry_out("okay thank you", "Anytime, sir.")
    assert not m.STATE["follow"] and m.spoken[-1] == "Anytime, sir."


def test_thanked_at_the_end_he_does_it_and_listens_no_longer(m, monkeypatch):
    """2 Jan: "O kadar bilmiyoruz, Jarvis. Teşekkürler şimdilik.", and he listened on until he was thanked once more."""
    for text, listens in (("Yarın 10'da uyandır. Teşekkürler Jarvis.", False), ("Yarın 10'da uyandır.", True)):
        monkeypatch.setattr(m, "transcribe", lambda audio, wake=False, text=text: text)
        m._carry_out(*m._understood(np.full(2 * m.SR, .1, dtype="float32"), 3, False))
        assert m.STATE["follow"] is listens and m.spoken[-1] == "Fine, sir.", text
    assert m.STATE["follow_until"] - time.time() < 4.1                                          # unthanked it is over after four seconds


@pytest.mark.parametrize("like, taken", [(.53, True), (.3, False), (None, False)])
def test_two_words_are_enough_when_it_is_surely_him(m, monkeypatch, like, taken):
    monkeypatch.setattr(m.voice_id, "talk", lambda sound: like)
    monkeypatch.setattr(m, "transcribe", lambda audio, wake=False: "Hatırlatmalarım ne?")
    assert bool(m._understood(np.full(2 * m.SR, .1, dtype="float32"), 3, False)) is taken


def waits(m, scores):
    """wait_for_wake() with these scores, one per frame of 80 ms; then listening is switched off. -> (woken?, frames it looked at)"""
    seen = []

    def predict(frame):
        seen.append(1)
        if len(seen) >= len(scores):
            m.STATE["listening"] = False
        return {"hey_jarvis": scores[min(len(seen), len(scores)) - 1]}
    m.audio_mod.oww = type("Wake", (), {"reset": lambda self: None, "predict": lambda self, frame: predict(frame)})()
    m.audio_mod.stream = type("Mic", (), {"read": lambda self, n: (np.full((n, 1), .05, dtype="float32"), False)})()
    m.audio_mod._score[0] = 0.0
    return m.wait_for_wake(), len(seen)


@pytest.mark.parametrize("scores, woken, score, frames", [
    ([0, .02, .2, .42, .5, .3, 0, 0], True, .5, 6),             # his usual call: the best of the next frames counts
    ([0, .41, .81, .9, 0], True, .81, 3),                       # sure at once: no need to wait, nor to ask the server
    ([0, .98, 0, 0], True, .98, 2), ([.16, 0, 0, 0, 0, 0], True, .16, 4),
    ([0, .14, .1, .03, .14, 0], False, 0, 6)])                  # talk in the room
def test_a_call_is_judged_by_its_best_moment(m, scores, woken, score, frames):
    assert waits(m, scores) == (woken, frames)
    assert m.audio_mod._score[0] == score and m.audio_mod.unsure() is (score < .6)


def test_what_he_says_while_the_score_is_looked_at_is_not_lost(m):
    waits(m, [0, 0, .2, .3, .3, .3, 0])
    kept = np.concatenate(list(m.audio_mod._woken_by))
    assert len(kept) >= 6 * 1280 and len(m.audio_mod.with_wake(np.zeros(1600, "float32"))) == len(kept) + 1600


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


@pytest.mark.parametrize("said, text", [
    ("Play Uzi's, uh, newest video.", "Play Uzi's newest video."), ("Uh, can you open YouTube?", "can you open YouTube?"),
    ("Hmm, pause the video.", "pause the video."), ("trade, um, durum", "trade durum"), ("ıı, bugün hava nasıl", "bugün hava nasıl"),
    ("Mm-hmm.", "Mm-hmm."), ("Uh.", "Uh."), ("open the album", "open the album"), ("eve gidiyorum", "eve gidiyorum")])
def test_an_uh_is_no_word(said, text):
    """30 Dec: with "uh" in the middle "the newest video" was not recognised, and a song started."""
    import speech_text
    assert speech_text._fix_misheard(said) == text


class Speaker:
    """sounddevice's OutputStream: what was played, and how it ended."""
    made = []

    def __init__(self, **k):
        self.blocks, self.end = 0, None
        Speaker.made.append(self)

    start = close = lambda self: None                                                                # noqa: E731
    stop = lambda self: setattr(self, "end", "stop")                                                  # noqa: E731
    abort = lambda self: setattr(self, "end", "abort")                                                # noqa: E731

    def write(self, block):
        self.blocks += 1
        time.sleep(0.002)


@pytest.fixture
def speaks(m, monkeypatch):
    """audio.say() with sentences of 100 blocks; .calls_after: after so many blocks of the microphone "hey jarvis" is heard."""
    a, told = m.audio_mod, types.SimpleNamespace(calls_after=10 ** 9, reads=0, fetched=[], his=True)
    Speaker.made = []

    def read(n):
        told.reads += 1
        time.sleep(0.001)
        return np.full((n, 1), .05, dtype="float32"), False
    monkeypatch.setattr(a, "stream", types.SimpleNamespace(read=read, read_available=0))
    monkeypatch.setattr(a, "oww", types.SimpleNamespace(
        reset=lambda: None, predict=lambda f: {"hey_jarvis": .3 if told.reads > told.calls_after else 0.0}))
    monkeypatch.setattr(a.sd, "OutputStream", Speaker, raising=False)
    monkeypatch.setattr(a, "_tts_chunks", lambda text: text.split("|"))
    monkeypatch.setattr(a, "_speakable", lambda text: text)
    monkeypatch.setattr(a, "spoken_part", lambda text: text)
    monkeypatch.setattr(a, "_fetch_wav", lambda chunk: told.fetched.append(chunk) or (16000, np.zeros(80000, dtype="float32"), "v"))
    monkeypatch.setattr(a.voice_id, "likeness", lambda sound: .8 if told.his else .1)
    monkeypatch.setattr(a.voice_id, "active", lambda: True)
    monkeypatch.setattr(a, "_reader", [threading.get_ident()])
    m.STATE.pop("cut", None)
    told.say = a.say
    return told


def test_hey_jarvis_ends_what_is_being_said(m, speaks):
    """30 Dec: "I cannot say yes before it has finished"."""
    speaks.calls_after = 20
    speaks.say("one|two|three")
    assert m.STATE["cut"] is True and Speaker.made[0].end == "abort" and Speaker.made[0].blocks < 90
    m.listen = lambda wait, long_ok=False: np.full(m.SR, .1, dtype="float32")
    m.wait_for_wake = lambda: pytest.fail("he has called already")
    m.STATE.update(follow=True, follow_until=time.time() + 5)
    sound, need, called = m._next_sound()
    assert len(sound) == m.SR and need == 1 and called and "cut" not in m.STATE and not m.STATE["follow"]
    # in the two seconds that woke him Jarvis spoke as well: the server took "hey jarvis" for something else, and he was not heard
    assert not m.audio_mod.unsure() and len(m.audio_mod.with_wake(sound)) == len(sound)


def test_he_is_on_the_phone(m, monkeypatch):
    """1 Jan: "yes, Jarvis" into the phone woke the one on the laptop as well."""
    m.STATE.pop("cut", None)
    m.STATE.update(follow=False, listening=True)
    m.wait_for_wake = lambda: True
    m.listen = lambda wait, long_ok=False: np.full(m.SR, .1, dtype="float32")
    m.STATE["on_call"] = time.time()
    assert m._next_sound() is None
    m.STATE["on_call"] = time.time() - 5                                    # it was over five seconds ago
    assert m._next_sound() is not None


def test_the_window_knows_what_is_being_said(m, speaks, monkeypatch):
    """The words in the middle of the screen come in time with the voice: which sentence, since when and for how long."""
    seen = []
    monkeypatch.setattr(m.audio_mod.sd, "OutputStream", type("Watched", (Speaker,), {
        "write": lambda self, block: seen.append(m.STATE["caption"])}), raising=False)
    t0 = time.time()
    speaks.say("one|two")
    assert [c[0] for c in dict.fromkeys(seen)] == ["one", "two"] and all(c[2] == 5.0 and t0 <= c[1] <= time.time() for c in seen)
    assert m.STATE["caption"] is None
    monkeypatch.setattr(m.audio_mod.sd, "OutputStream", type("Broken", (Speaker,), {"write": lambda self, block: 1 / 0}), raising=False)
    with pytest.raises(ZeroDivisionError):                       # the loudspeaker goes away: the words do not stay for ever
        speaks.say("one")
    assert m.STATE["caption"] is None


@pytest.mark.parametrize("why", ["nobody calls", "somebody else", "another thread", "not listening"])
def test_otherwise_it_is_said_to_the_end(m, speaks, monkeypatch, why):
    if why != "nobody calls":
        speaks.calls_after = 5
    speaks.his = why != "somebody else"
    if why == "another thread":                                  # a greeting: the voice loop is listening itself at that moment
        monkeypatch.setattr(m.audio_mod, "_reader", [0])
    m.STATE["listening"] = why != "not listening"
    speaks.say("one|two")
    assert "cut" not in m.STATE and Speaker.made[0].end == "stop" and Speaker.made[0].blocks == 200 and speaks.fetched == ["one", "two"]
    assert bool(speaks.reads) is (why in ("nobody calls", "somebody else"))
    assert not [t for t in threading.enumerate() if t.name == "meanwhile"]


@pytest.mark.parametrize("raw, counts", [
    ("Hey Jarvis, play some music", 1), ("Hey, Jarvis.", 1), ("Jarvis, what time is it", 1), ("A Jarvis open YouTube", 1),
    ("They Jarvis, stop", 1),
    ("that was good. Hey Jarvis, next", 1), ("so I said that. Jarvis, next", 1), ("what is the weather", 1), ("", 1),
    ("Yeah Jarvis, stop", 1),
    ("Yes, Jarvis. How is the weather?", 0), ("Okay, Jarvis. Thank you. Goodbye.", 0), ("thank you Jarvis", 0), ("Evet Jarvis", 0),
    ("I am working on my Jarvis now", 0), ("tamam jarvis", 0), ("bu Jarvis iyi", 0)])
def test_only_hey_calls_him(m, raw, counts):
    """1 Jan: "yes, Jarvis" into the phone woke the laptop. It must not, phone or no phone."""
    assert m.call_only(raw) == (raw if counts else "")
