"""Only the owner's voice wakes Jarvis. The speaker model is not here (28 MB): a stand-in tells voices apart by their pitch."""
import json
import os
import sys
import types

import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_app_cleanup import APP, load  # noqa: E402

HIS, OTHER, B = 150, 900, 800


def tone(pitch, seconds, level=.05):
    t = np.arange(int(seconds * 16000)) / 16000
    return (level * np.sin(2 * np.pi * pitch * t)).astype("float32")


def quiet(seconds):
    return np.random.default_rng(1).normal(0, .0003, int(seconds * 16000)).astype("float32")


def by_pitch(x):
    """Instead of the speaker model: does the sound lie below or above 500 Hz?"""
    f = np.abs(np.fft.rfft(x)) ** 2
    k = int(500 * len(x) / 16000)
    v = np.array([f[1:k].sum(), f[k:].sum()])
    return v / np.linalg.norm(v)


@pytest.fixture
def m(tmp_path, monkeypatch, request):
    app = load(os.path.join(APP, "jarvis_app.py"), "app_voice_" + str(abs(hash(request.node.name))))
    v = app.voice_id
    for name in ("MODEL", "PROFILE", "RECORDING", "OFF"):
        monkeypatch.setattr(v, name, str(tmp_path / os.path.basename(getattr(v, name))))
    app.lines, app.real_numbers = [], v._numbers
    for mod in (v, app.audio_mod, app):
        monkeypatch.setattr(mod, "log", lambda *a: app.lines.append(" ".join(map(str, a))))
    monkeypatch.setattr(v, "_numbers", by_pitch)
    app.STATE.update(listening=True, busy=False, follow=False, asked=False, ui="idle")
    app.STATE.pop("clicked", None)
    return app


def knows_him(m):
    v = m.voice_id
    v._him[0] = v._unit(v._numbers(tone(HIS, 1)))
    return v


# ---------------------------------------------------------------- the sound in numbers
def test_the_spectrum_is_that_of_kaldi(m):
    """The model was trained on Kaldi's numbers; these were computed by kaldi-native-fbank."""
    t = np.arange(8000) / 16000
    x = .3 * np.sin(2 * np.pi * 150 * t) + .1 * np.sin(2 * np.pi * 1200 * t * (1 + .2 * t)) + .02 * np.sin(2 * np.pi * 4000 * t)
    f = m.voice_id.fbank(x.astype("float32"))
    assert f.shape == (50, 80)
    for (i, j), want in {(0, 0): -3.168, (0, 5): .592, (10, 5): 1.155, (10, 33): 1.838, (25, 60): -1.384, (49, 79): -7.106,
                         (49, 2): -.391}.items():
        assert abs(f[i, j] - want) < .002, (i, j)


def test_what_the_model_is_given_and_gives(m):
    """The spectrum without its average, as it was trained; its numbers come back with the length 1."""
    voice_id, given = m.voice_id, []

    class Model:
        def get_inputs(self):
            return [types.SimpleNamespace(name="x")]

        def run(self, _, inputs):
            given.append(inputs["x"])
            return [np.array([[3.0, 4.0]])]
    voice_id._model[0] = Model()
    assert np.allclose(m.real_numbers(tone(HIS, 1)), [.6, .8])
    assert given[0].shape == (1, 100, 80) and given[0].dtype == np.float32 and abs(given[0][0].mean(0)).max() < 1e-4


def test_the_call_is_cut_out_of_what_was_said_before_it(m):
    v = m.voice_id
    x = np.concatenate([tone(OTHER, .8), quiet(.4), tone(HIS, .7), quiet(.1)])
    cut = v._spoken(x, 1.3, .7)
    assert .7 * 16000 <= len(cut) <= .95 * 16000 and v._numbers(cut) @ v._numbers(tone(HIS, 1)) > .99
    assert len(v._spoken(np.concatenate([tone(HIS, 2)]), 1.3, .7)) <= 1.5 * 16000              # a long sentence: its end
    assert .7 * 16000 <= len(v._spoken(np.concatenate([quiet(1.7), tone(HIS, .2), quiet(.1)]), 1.3, .7))
    assert len(v._spoken(np.zeros(32000, "float32"), 1.3, .7)) == 0


# ---------------------------------------------------------------- who may call
def plays(m, *sounds):
    """The microphone gives these sounds, then listening is switched off; loud = a call for the detector, as with the real one."""
    x = np.concatenate(sounds)
    blocks = [x[i:i + B] for i in range(0, len(x) - B + 1, B)]

    def read(n):
        if len(blocks) == 1:
            m.STATE["listening"] = False
        return blocks.pop(0).reshape(-1, 1), False
    heard = []

    def predict(frame):
        heard.append(float(np.abs(frame).max()) > 3000)
        return {"hey_jarvis": .9 if heard[-6:] == [True] * 6 else 0.0}                          # half a second of speech
    m.audio_mod.stream = types.SimpleNamespace(read=read)
    m.audio_mod.oww = types.SimpleNamespace(reset=heard.clear, predict=predict)
    return blocks


def test_only_his_call_wakes_him(m):
    knows_him(m)
    left = plays(m, quiet(1), tone(OTHER, .8), quiet(2), tone(HIS, .8), quiet(1))
    assert m.wait_for_wake() is True
    said = [x for x in m.lines if "called" in x or "wake word" in x]
    assert len(said) == 2 and said[0].startswith("somebody else called (0.90") and said[1].startswith("wake word (0.90")
    assert "his voice 1.00" in said[1] and len(left) * .05 < 1.5
    woken_by = np.concatenate(list(m.audio_mod._woken_by))
    assert len(woken_by) == 32000 and m.voice_id._numbers(woken_by[-9600:]) @ m.voice_id._him[0] > .9


def test_the_rest_of_somebody_elses_call_does_not_get_in(m):
    """In the first trial the rest of a refused call was taken for a second one, with too little sound to judge it, and let in."""
    knows_him(m)
    plays(m, quiet(1), tone(OTHER, 1.1), quiet(2))
    assert m.wait_for_wake() is False
    assert any("somebody else" in x for x in m.lines) and not any("wake word (" in x for x in m.lines)


def test_without_a_profile_or_switched_off_everybody_may_call(m):
    v = m.voice_id
    plays(m, quiet(1), tone(OTHER, .8), quiet(1))
    assert v.likeness(tone(OTHER, 2)) is None and m.wait_for_wake() is True and "his voice" not in m.lines[-1]
    knows_him(m)
    v.only_him(False)
    assert v.known() and not v.active() and v.likeness(tone(OTHER, 2)) is None and v.talk(tone(OTHER, 2)) is None
    v.only_him(True)
    assert v.active() and v.likeness(tone(OTHER, 2)) < v.LIMIT < v.likeness(tone(HIS, 2))


def test_he_himself_may_call_right_after_somebody_else(m):
    """The detector is not started anew after a stranger's call: it would need a second to hear anything."""
    knows_him(m)
    resets = []
    plays(m, quiet(1), tone(OTHER, .8), quiet(.5), tone(HIS, .8), quiet(1))
    forget = m.audio_mod.oww.reset
    m.audio_mod.oww.reset = lambda: resets.append(1) or forget()
    assert m.wait_for_wake() is True and len(resets) == 1


@pytest.mark.parametrize("score, his, woken", [(.12, True, True), (.12, False, False), (.08, True, False), (.2, False, True)])
def test_a_weak_call_is_enough_where_his_voice_is_known(m, score, his, woken):
    if his:
        knows_him(m)
    plays(m, quiet(1), tone(HIS, .8), quiet(1))
    strong = m.audio_mod.oww.predict
    m.audio_mod.oww.predict = lambda frame: {"hey_jarvis": score if strong(frame)["hey_jarvis"] else 0.0}
    assert m.wait_for_wake() is woken


def test_too_little_sound_is_not_his_call(m):
    v = knows_him(m)
    assert v.likeness(tone(HIS, .3)) == 0.0                                 # and not "cannot say", which lets everybody in
    assert v.talk(tone(HIS, .5)) is None                                    # a short "yes" after an answer is not judged


def test_a_fault_never_makes_him_deaf(m, monkeypatch):
    v = knows_him(m)
    monkeypatch.setattr(v, "_numbers", lambda x: 1 / 0)
    plays(m, quiet(1), tone(HIS, .8), quiet(1))
    assert m.wait_for_wake() is True and not v.known() and any("not checked any more" in x for x in m.lines)


# ---------------------------------------------------------------- what is said after an answer
@pytest.mark.parametrize("pitch, seconds, called, clicked, taken", [
    (HIS, 2, False, False, True), (OTHER, 2, False, False, False),          # a film goes on talking after his answer
    (OTHER, 2, True, False, True),                                          # he called, and lets a friend ask
    (OTHER, 2, False, True, True), (OTHER, .6, False, False, True)])        # clicked on the orb; too short to tell
def test_after_an_answer_only_he_is_listened_to(m, monkeypatch, pitch, seconds, called, clicked, taken):
    knows_him(m)
    monkeypatch.setattr(m, "transcribe", lambda *a: "what time is it now" if seconds > 1 else "yes please")
    if clicked:
        m.Controller(None).on_click_talk()
    got = m._understood(tone(pitch, seconds, .2), 1, called)
    assert (got is not None) is taken and ("not him, ignored" in m.lines) is not taken
    assert "clicked" not in m.STATE and m.STATE["ui"] == ("thinking" if taken else "idle")


# ---------------------------------------------------------------- learning his voice
def recording(m, *pitches, loop=0.0):
    """As record_room.py saves it: a call every two seconds."""
    x = np.concatenate([np.concatenate([quiet(1.2), tone(p, .8)]) for p in pitches] + [quiet(1)])
    n = len(x) // B
    np.savez(m.voice_id.RECORDING, mic=(x * 32767).astype("int16"), loop=np.full(len(x), int(loop * 32767), "int16"),
             at=np.arange(1, n + 1) * B, marks=json.dumps({}), info="{}")


def ear(m):
    heard = []

    def predict(frame):
        heard.append(float(np.abs(frame).max()) > 3000)
        return {"hey_jarvis": .9 if heard[-6:] == [True] * 6 else 0.0}
    return m.audio_mod.Ear(types.SimpleNamespace(reset=heard.clear, predict=predict), 8.0)


def test_his_calls_are_found_in_the_recording_and_a_strange_one_is_left_out(m):
    v = m.voice_id
    recording(m, HIS, HIS, OTHER, HIS, HIS, HIS, HIS)
    calls = v.calls_in(v.RECORDING, ear(m))
    assert len(calls) == 7 and {len(c) for c in calls} <= {32000, *range(16000, 32001, B)}
    prints = v.learn(v.RECORDING, ear(m))
    assert len(prints) == 6 and min(p @ v._numbers(tone(HIS, 1)) for p in prints) > .9


def test_too_few_calls_make_no_profile(m):
    recording(m, HIS, HIS, HIS)
    assert m.voice_id.learn(m.voice_id.RECORDING, ear(m)) is None and not os.path.exists(m.voice_id.PROFILE)
    assert "only 3 calls" in m.lines[-1]


def starts(m, monkeypatch):
    """voice_id.start() with the model already there."""
    v, made = m.voice_id, []
    open(v.MODEL, "w").close()
    fake = types.ModuleType("onnxruntime")
    fake.SessionOptions, fake.InferenceSession = types.SimpleNamespace, lambda *a, **k: "the model"
    monkeypatch.setitem(sys.modules, "onnxruntime", fake)
    v._him[0] = None
    v.start(lambda: made.append(1) or ear(m))
    return len(made)


def test_the_profile_is_learned_once_and_again_after_a_new_recording(m, monkeypatch):
    v = m.voice_id
    recording(m, *[HIS] * 6)
    assert starts(m, monkeypatch) == 1 and v.active() and "only the owner's voice wakes me (6 calls" in m.lines[-1]
    assert starts(m, monkeypatch) == 0 and v.active()                       # from the file now
    os.remove(v.RECORDING)
    assert starts(m, monkeypatch) == 0 and v.active()                       # the recording is no longer needed
    recording(m, *[OTHER] * 7)
    os.utime(v.RECORDING, (1, 1))
    assert starts(m, monkeypatch) == 1 and v.likeness(tone(OTHER, 2)) > .9
    monkeypatch.setattr(v, "SHA256", "another model")
    assert starts(m, monkeypatch) == 1


def test_a_damaged_profile_is_made_anew(m, monkeypatch):
    recording(m, *[HIS] * 6)
    with open(m.voice_id.PROFILE, "wb") as f:
        f.write(b"half a file")
    assert starts(m, monkeypatch) == 1 and m.voice_id.active()


def test_without_a_recording_nothing_is_fetched(m, monkeypatch):
    monkeypatch.setattr(m.voice_id, "_fetch", lambda: pytest.fail("fetched"))
    m.voice_id.start(lambda: None)
    assert not m.voice_id.known() and "everybody can wake me" in m.lines[-1]


def test_a_wrong_file_from_the_internet_is_not_used(m, monkeypatch):
    v = m.voice_id
    recording(m, *[HIS] * 6)
    monkeypatch.setitem(sys.modules, "requests", types.SimpleNamespace(get=lambda url, timeout: types.SimpleNamespace(content=b"a page")))
    v.start(lambda: None)
    assert not v.known() and not os.path.exists(v.MODEL) and "not the one it should be" in m.lines[-1]


def test_the_app_starts_it_when_it_is_ready_to_listen(m, monkeypatch):
    class Stop(BaseException):
        pass

    def stop():
        raise Stop()
    ears = []
    monkeypatch.setattr(m, "_get_ready", lambda: True)
    monkeypatch.setattr(m.voice_id, "start_later", ears.append)
    monkeypatch.setattr(m, "_next_sound", stop)
    with pytest.raises(Stop):
        m.voice_loop()
    assert ears == [m.audio_mod.new_ear]


# ---------------------------------------------------------------- the menu
@pytest.mark.parametrize("known, pick, off", [(False, None, False), (True, "Only my voice: on", True), (True, "Quit", False)])
def test_the_menu_switches_it(m, monkeypatch, known, pick, off):
    hud, shown, quits = sys.modules["jarvis_hud"], [], []
    if known:
        knows_him(m)

    class Menu:
        def __init__(self, *a):
            pass

        def setStyleSheet(self, s):
            pass

        def addAction(self, text):
            shown.append(text)
            return text

        def exec(self, pos):
            return pick
    monkeypatch.setattr(hud, "QMenu", Menu)
    window = types.SimpleNamespace(ctl=types.SimpleNamespace(state={}, on_quit=lambda: quits.append(1)), mode="full", trusted=lambda: None)
    hud.HUD.show_menu(window, None)
    assert any("Only my voice" in x for x in shown) is known and os.path.exists(m.voice_id.OFF) is off and len(quits) == (pick == "Quit")


# ---------------------------------------------------------------- learning from day to day, and what Jarvis knows of it
def test_he_learns_from_calls_that_are_surely_his(m, monkeypatch):
    v = m.voice_id
    recording(m, *[HIS] * 6)
    starts(m, monkeypatch)
    today = tone(HIS, 1.9) + tone(OTHER, 1.9, .035)                           # his voice is a little different today
    before = v.likeness(today)
    assert v.SURELY < before < .95
    for _ in range(3):
        assert v.remember(today) is not None
    assert v.likeness(today) > before + .02 and "learned from this call" in m.lines[-1]
    assert v.remember(tone(OTHER, 2)) is None and len(v._calls["later"]) == 3  # nobody else is learned
    assert starts(m, monkeypatch) == 0 and len(v._calls["later"]) == 3 and "3 of them new" in m.lines[-1]        # after a restart too
    for _ in range(v.KEEP + 5):
        v.remember(today)
    assert len(v._calls["later"]) == v.KEEP and v.likeness(tone(HIS, 2)) > .9  # and the recorded calls keep half of the weight
    recording(m, *[HIS] * 7)
    os.utime(v.RECORDING, (5, 5))
    assert starts(m, monkeypatch) == 1 and not len(v._calls["later"])          # a new recording: from the beginning


def test_only_an_answered_call_is_learned_from(m, monkeypatch):
    learned = []
    monkeypatch.setattr(m.voice_id, "remember", learned.append)
    monkeypatch.setattr(m.threading, "Thread", lambda target, args, daemon: types.SimpleNamespace(start=lambda: target(*args)))
    m.audio_mod._woken_by.append(np.ones(B, "float32"))
    for text, called, count in (("what time is it", True, 1), ("what time is it", False, 1), ("", True, 1)):
        monkeypatch.setattr(m, "transcribe", lambda *a, text=text: text)
        m._understood(tone(HIS, 2, .2), 1, called)
        assert len(learned) == count
    assert len(learned[0]) == B


@pytest.mark.parametrize("text, only", [
    ("only listen to me", True), ("Listen only to me.", True), ("listen to my voice only", True), ("sadece beni dinle", True),
    ("Yalnızca benim sesimi dinle!", True), ("listen to everyone", False), ("listen to everybody's voice", False), ("herkesi dinle", False),
    ("only listen to music", None), ("listen to me", None), ("sadece beni mi dinliyorsun?", None), ("do you listen to everyone?", None)])
def test_he_can_say_whom_to_listen_to(m, text, only):
    v = knows_him(m)
    v.only_him(only is False)
    said = m.lc.handle(text) if only is not None else v.command(text)
    assert v.active() is (only is not None and only) and (said is None) is (only is None)
    assert v.who() == ("him" if v.active() else "everybody")


def test_a_voice_that_is_not_known_cannot_be_the_only_one(m):
    v = m.voice_id
    v._him[0] = None
    assert "do not know your voice" in v.command("only listen to me") and v.who() == "everybody, his voice is not known here"


def test_the_server_is_told_whom_he_listens_to(m, monkeypatch):
    link, sent = sys.modules["server_link"], []
    knows_him(m)
    monkeypatch.setattr(link, "_connected", lambda: None)
    monkeypatch.setattr(link.requests, "post", lambda url, json, timeout: sent.append(json) or types.SimpleNamespace(
        json=lambda: {"reply": "ok"}))
    link.think("hello", spoken=True)
    assert sent[0]["hears"] == "him" and sent[0]["via"] == "pc-voice"
