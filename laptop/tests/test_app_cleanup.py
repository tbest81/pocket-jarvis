"""jarvis_app.py after removing dead code (old Kokoro/Whisper leftovers): it must still load, and its text
helpers must behave exactly like before. Qt, the microphone and Windows sounds are faked so this runs anywhere."""
import importlib.util
import os
import sys
import time
import types

import pytest


HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)


class _Meta(type):
    def __getattr__(cls, name):                   # Qt.AlignCenter, QPainter.Antialiasing ...
        return _Any()

    def __or__(cls, other):
        return cls

    __ror__ = __or__


class _Any(metaclass=_Meta):
    def __init__(self, *a, **k):
        pass

    def __call__(self, *a, **k):
        return _Any()

    def __getattr__(self, name):
        return _Any()

    def __or__(self, other):
        return self

    __ror__ = __or__


def _fake_module(name):
    mod = types.ModuleType(name)
    mod.__getattr__ = lambda attr: _Meta(attr, (_Any,), {})
    return mod


def _fake_env():
    for name in ("PySide6", "PySide6.QtCore", "PySide6.QtGui", "PySide6.QtOpenGL", "PySide6.QtWidgets", "sounddevice", "winsound",
                 "jarvis_orb", "pc_remote", "onnxruntime"):
        sys.modules[name] = _fake_module(name)
    sys.path.insert(0, APP)


LAPTOP_MODULES = ("instance", "common", "speech_text", "server_link", "audio", "bubble", "jarvis_hud", "local_commands", "talk",
                  "activity", "echo", "voice_id", "browser", "desk", "scene", "figures", "holo", "backdrop", "cards",
                  "charts")


def load(path, name):
    _fake_env()
    for m in LAPTOP_MODULES:                      # fresh copies, so settings are read again for every test
        sys.modules.pop(m, None)
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_app_loads_without_dead_code():
    m = load(os.path.join(APP, "jarvis_app.py"), "app_new")
    for dead in ("beep", "_voice_cfg", "HOTWORDS", "PROMPT", "HOT_OK", "EXTRA_OK", "CURRENT_LANG", "difflib"):
        assert not hasattr(m, dead), dead
    assert "jarvis_orb" not in open(os.path.join(APP, "jarvis_app.py"), encoding="utf-8").read()


def test_server_address_comes_from_laptop_env(tmp_path, monkeypatch):
    for f in os.listdir(APP):                     # no real IP address in any laptop file
        if f.endswith(".py"):
            src = open(os.path.join(APP, f), encoding="utf-8").read()
            assert not __import__("re").search(r"\d+\.\d+\.\d+\.\d+",
                                               src.replace("127.0.0.1", "").replace("203.0.113.10", "")), f
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("JARVIS_SERVER", raising=False)
    (tmp_path / "jarvis-data").mkdir()
    (tmp_path / "jarvis-data" / "laptop.env").write_text("OTHER=1\nJARVIS_SERVER=root@203.0.113.10\n")
    m = load(os.path.join(APP, "jarvis_app.py"), "app_env")
    assert m.SERVER == "root@203.0.113.10"


def test_follow_up_accepts_wake_up_but_not_chatter():
    m = load(os.path.join(APP, "jarvis_app.py"), "app_follow")
    ok = lambda t: bool(m.SHORT_CMD_RE.fullmatch(t.strip(" .,!?")))
    assert ok("Wake up.") and ok("wake up jarvis") and ok("pause") and ok("sesi kıs")
    assert not ok("wake up early tomorrow") and not ok("I need to wake up") and not ok("what's up")


# ---------------------------------------------------------------- the split into modules
def test_app_is_split_into_small_modules():
    for f in ("common", "speech_text", "server_link", "audio", "bubble", "instance", "jarvis_app", "talk", "activity", "echo",
              "voice_id"):
        n = len(open(os.path.join(APP, f + ".py"), encoding="utf-8").read().splitlines())
        assert n < 320, (f, n)


def test_quit_stops_the_live_tunnel():
    """The tunnel is created later by server_link; quitting must stop that one (not a stale copy)."""
    m = load(os.path.join(APP, "jarvis_app.py"), "app_quit")
    stopped = []
    m.server_link.tunnel = types.SimpleNamespace(terminate=lambda: stopped.append(1))
    m.Controller(types.SimpleNamespace(quit=lambda: stopped.append("quit"))).on_quit()
    assert stopped == [1, "quit"]


def test_wake_word_uses_the_model_and_microphone_set_at_startup():
    import numpy as np
    m = load(os.path.join(APP, "jarvis_app.py"), "app_wake")
    m.audio_mod.oww = types.SimpleNamespace(reset=lambda: None, predict=lambda frame: {"hey_jarvis": 0.9})
    m.audio_mod.stream = types.SimpleNamespace(read=lambda n: (np.full((n, 1), 0.05, dtype=np.float32), None))
    m.STATE["listening"] = True
    assert m.wait_for_wake() is True


def test_say_is_reachable_for_local_commands_greetings():
    m = load(os.path.join(APP, "jarvis_app.py"), "app_say")
    assert callable(m.say) and m.say is m.audio_mod.say


def test_main_loop_never_keeps_a_copy_of_live_state():
    """stream, oww, tunnel and BRIDGE change while running; jarvis_app must always reach them through their
    module (audio.stream, server_link.tunnel ...), never by a bare name that could be a stale copy."""
    import ast
    tree = ast.parse(open(os.path.join(APP, "jarvis_app.py"), encoding="utf-8").read())
    bare = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} & {"stream", "oww", "tunnel", "BRIDGE"}
    assert not bare, bare
    assert not any(isinstance(n, ast.Call) and getattr(n.func, "id", "") == "globals" for n in ast.walk(tree))


def test_no_function_hides_a_module_with_a_local_variable():
    """A local variable named like an imported module (e.g. 'audio') makes every use of the module in that
    function fail at run time ('cannot access local variable'). This happened once; never again."""
    import ast
    for f in os.listdir(APP):
        if not f.endswith(".py"):
            continue
        tree = ast.parse(open(os.path.join(APP, f), encoding="utf-8").read())
        modules = {a.asname or a.name.split(".")[0] for n in tree.body if isinstance(n, ast.Import) for a in n.names}
        for fn in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
            assigned = {t.id for n in ast.walk(fn) if isinstance(n, (ast.Assign, ast.AugAssign, ast.For, ast.With))
                        for t in ast.walk(n.targets[0] if isinstance(n, ast.Assign) else
                                          (n.target if not isinstance(n, ast.With) else n))
                        if isinstance(t, ast.Name) and isinstance(t.ctx, ast.Store)}
            assert not (assigned & modules), (f, fn.name, assigned & modules)


def test_main_loop_starts_up():
    """Run the real start-up part of the main loop with a fake microphone and wake-word model."""
    import numpy as np
    m = load(os.path.join(APP, "jarvis_app.py"), "app_start")
    owm = types.ModuleType("openwakeword.model")
    owm.Model = lambda **k: types.SimpleNamespace(reset=lambda: None, predict=lambda f: {"hey_jarvis": 0.0})
    sys.modules["openwakeword"] = types.ModuleType("openwakeword")
    sys.modules["openwakeword.model"] = owm
    sys.modules["openwakeword.utils"] = types.SimpleNamespace(download_models=lambda names: None)
    m.ensure_tunnel = lambda: None
    m.open_stream = lambda: setattr(m.audio_mod, "stream", types.SimpleNamespace(
        read=lambda n: (np.full((n, 1), 0.01, dtype=np.float32), None)))
    m.STATE["listening"] = False                       # stop right after start-up
    logged = []
    m.log = lambda *a: logged.append(" ".join(map(str, a)))
    t = __import__("threading").Thread(target=m.voice_loop, daemon=True)
    t.start()
    t.join(2)
    assert any("ready (cloud voice" in l for l in logged), logged
    assert not any("startup error" in l for l in logged), logged


def test_opening_jarvis_again_brings_the_running_window_back():
    import socket as _s
    import threading as _t
    load(os.path.join(APP, "jarvis_app.py"), "app_front")
    m = sys.modules["instance"]
    lock = _s.socket()
    lock.bind(("127.0.0.1", 0))
    m.LOCK_PORT = lock.getsockname()[1]
    shown = _t.Event()
    bridge = types.SimpleNamespace(show=types.SimpleNamespace(emit=shown.set))
    _t.Thread(target=m._show_requests, args=(lock, bridge), daemon=True).start()
    time.sleep(0.1)
    assert m._wake_running_copy() is True            # the second start reaches the running copy ...
    assert shown.wait(2)                               # ... which shows its window
    lock.close()
    m.LOCK_PORT = 1                                    # nothing listens: the old behaviour (just exit)
    assert m._wake_running_copy() is False


def test_bring_to_front_restores_a_minimised_window():
    load(os.path.join(APP, "jarvis_app.py"), "app_front2")
    m = sys.modules["instance"]
    calls = []
    win = types.SimpleNamespace(isMinimized=lambda: True, showNormal=lambda: calls.append("normal"),
                                show=lambda: calls.append("show"), raise_=lambda: calls.append("raise"),
                                activateWindow=lambda: calls.append("activate"))
    m._bring_to_front(win)
    assert calls == ["normal", "raise", "activate"]


def test_start_up_logs_each_step_and_skips_download_when_model_is_there(tmp_path):
    import numpy as np
    m = load(os.path.join(APP, "jarvis_app.py"), "app_steps")
    pkg = tmp_path / "openwakeword"
    (pkg / "resources" / "models").mkdir(parents=True)
    (pkg / "resources" / "models" / "hey_jarvis_v0.1.onnx").write_text("x")
    oww = types.ModuleType("openwakeword")
    oww.__file__ = str(pkg / "__init__.py")
    owm = types.ModuleType("openwakeword.model")
    owm.Model = lambda **k: types.SimpleNamespace(reset=lambda: None, predict=lambda f: {"hey_jarvis": 0.0})
    downloads = []
    sys.modules["openwakeword"] = oww
    sys.modules["openwakeword.model"] = owm
    sys.modules["openwakeword.utils"] = types.SimpleNamespace(download_models=lambda n: downloads.append(n))
    m.ensure_tunnel = lambda: None
    m.open_stream = lambda: setattr(m.audio_mod, "stream", types.SimpleNamespace(
        read=lambda n: (np.full((n, 1), 0.01, dtype=np.float32), None)))
    m.STATE["listening"] = False
    logged = []
    m.log = lambda *a: logged.append(" ".join(map(str, a)))
    th = __import__("threading").Thread(target=m.voice_loop, daemon=True)
    th.start()
    th.join(2)
    steps = [l for l in logged if l.startswith("start-up steps:")]
    assert steps and "tunnel" in steps[0] and "wake model" in steps[0] and "microphone" in steps[0], logged
    assert downloads == [] and "wake download" not in steps[0]        # model on disk: no online check


def test_the_wake_word_loads_without_the_training_libraries(tmp_path, monkeypatch):
    """25 Dec: after a reboot "hey jarvis" was ready only after 38 s, mostly scikit-learn and scipy that it never uses."""
    pkg = tmp_path / "openwakeword"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("from openwakeword.model import Model\n"
                                     "from openwakeword.custom_verifier_model import train_custom_verifier\n")
    (pkg / "model.py").write_text("class Model:\n    pass\n")
    (pkg / "custom_verifier_model.py").write_text("raise RuntimeError('scikit-learn was loaded')\n")
    m = load(os.path.join(APP, "jarvis_app.py"), "app_wake")
    assert m.STATE["ui"] == "starting"                 # not "thinking": nobody asked anything yet
    for name in [n for n in sys.modules if n.startswith("openwakeword")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.syspath_prepend(str(tmp_path))
    try:
        assert m.audio_mod.wake_model_class().__module__ == "openwakeword.model"
    finally:
        for name in [n for n in sys.modules if n.startswith("openwakeword")]:
            del sys.modules[name]


def test_two_threads_never_start_two_tunnels():
    import threading as _t
    load(os.path.join(APP, "jarvis_app.py"), "app_tun")
    sl = sys.modules["server_link"]
    started = []
    sl.port_open = lambda: False
    sl.SERVER = "root@203.0.113.10"
    sl.tunnel = None

    def fake_popen(*a, **k):
        time.sleep(0.2)
        started.append(1)
        return types.SimpleNamespace(poll=lambda: None)

    sl.subprocess = types.SimpleNamespace(Popen=fake_popen)
    ts = [_t.Thread(target=sl.ensure_tunnel) for _ in range(2)]
    [x.start() for x in ts]
    [x.join() for x in ts]
    assert started == [1]


def test_whatsapp_alerts_pop_up_on_the_laptop(monkeypatch):
    """24 Dec: every WhatsApp alert also slides in at the top in Jarvis's own bubble, with a chime."""
    _fake_env()
    sys.path.insert(0, APP)
    import notices
    assert notices.as_html("New mail: Ali <a@b.c>: dinner?") == "<span>New mail: Ali &lt;a@b.c&gt;: dinner?</span>"
    assert notices.as_html("\U0001F6A8 Sir, a BTC long opened\nentry 45000") == \
        "<span><b>\U0001F6A8 Sir, a BTC long opened</b><br>entry 45000</span>"
    shown, logged, rang = [], [], []
    monkeypatch.setattr(notices, "chime", lambda urgent=False: rang.append(urgent))
    bubble = type("B", (), {"show_text": lambda self, t, secs: shown.append(secs)})()
    hud = type("H", (), {"notices": type("L", (), {"push": lambda self, t: logged.append(t)})()})()
    notices.popup(bubble, hud, "\U0001F6A8 stop loss hit")
    notices.popup(bubble, hud, "New mail: Ali")
    assert shown == [15, 8] and rang == [True, False]          # urgent ones stay longer and ring differently
    assert logged == ["\U0001F6A8 stop loss hit", "New mail: Ali"]      # kept in the notifications box
    w = notices.chime_wave(True)
    assert len(w) == 3 * int(notices.RATE * 0.13) and abs(w).max() <= 0.23 and abs(w[0]) < 0.01   # soft, no click

    sys.modules.setdefault("mss", type(sys)("mss"))
    pc_remote = load(os.path.join(APP, "pc_remote.py"), "pc_remote_real")   # the real file, not the stand-in
    import common
    got = []
    common.BRIDGE = type("B", (), {"notify": type("S", (), {"emit": lambda self, t: got.append(t)})()})()
    pc_remote.notify_on_pc("hello")
    assert got == ["hello"]


def test_a_long_answer_is_not_cut_off_mid_thought():
    """24 Dec: a 430-character answer stopped in the middle when spoken."""
    sys.path.insert(0, APP)
    import speech_text as st
    short = "Şu an laptopunuz üzerinden konuşuyorsunuz, sir."
    assert st.spoken_part(short) == short
    long_tr = "Ekran yansıtma derken fiziksel bir monitörü kastetmedim. " * 15
    spoken = st.spoken_part(long_tr)
    assert spoken.endswith("Devamı ekranda, sir.") and len(spoken) < st.SPEAK_MAX + 40
    assert st.spoken_part("All good here. " * 60).endswith("The rest is on the screen, sir.")


def test_a_microphone_that_is_not_ready_is_tried_again():
    """Sound that was still waking up after a reboot left Jarvis deaf until he was restarted."""
    import time
    import numpy as np
    m = load(os.path.join(APP, "jarvis_app.py"), "app_start_again")
    owm = types.ModuleType("openwakeword.model")
    owm.Model = lambda **k: types.SimpleNamespace(reset=lambda: None, predict=lambda f: {"hey_jarvis": 0.0})
    sys.modules["openwakeword"] = types.ModuleType("openwakeword")
    sys.modules["openwakeword.model"] = owm
    sys.modules["openwakeword.utils"] = types.SimpleNamespace(download_models=lambda names: None)
    m.ensure_tunnel = lambda: None
    real = __import__("threading")
    m.threading = types.SimpleNamespace(Timer=lambda wait, fn: real.Timer(0.02, fn))
    tries = []

    def open_stream():
        tries.append(1)
        if len(tries) < 3:
            raise RuntimeError("no input device")
        m.audio_mod.stream = types.SimpleNamespace(read=lambda n: (np.full((n, 1), 0.01, dtype=np.float32), None))
    m.open_stream = open_stream
    m.STATE["listening"] = False
    logged = []
    m.log = lambda *a: logged.append(" ".join(map(str, a)))

    def flush():                                  # the loop runs in a thread of its own: end it, or the test run never does
        raise SystemExit
    m.flush = flush
    m.voice_loop()
    end = time.time() + 5
    while time.time() < end and not any("ready (cloud voice" in x for x in logged):
        time.sleep(0.02)
    assert len(tries) == 3 and sum("startup error" in x for x in logged) == 2 and any("ready (cloud voice" in x for x in logged)


def _one_command(name, local, playing=False):
    """Runs the listening loop for one spoken command and returns STATE as it is when he can speak again."""
    import numpy as np
    m = load(os.path.join(APP, "jarvis_app.py"), name)

    class Stop(BaseException):
        pass
    m.ensure_tunnel = m.open_stream = lambda: None
    m.audio_mod.wake_model_class = lambda: lambda **k: None
    m.audio_mod.wake_model_present = lambda: True
    m.audio_mod.stream = types.SimpleNamespace(read=lambda n: (np.full((n, 1), 0.01, dtype=np.float32), None))
    m.STATE.update(listening=True, busy=False, follow=False)
    heard = [np.full(32000, 0.2, dtype=np.float32)]
    m.wait_for_wake = lambda: bool(heard) or (_ for _ in ()).throw(Stop())
    windows = []
    m.listen = lambda *a, **k: heard.pop() if heard else windows.append(1) or (_ for _ in ()).throw(Stop())
    m.transcribe = lambda audio, wake=False: "play some music" if local else "what time is it"
    m.lc.handle = lambda text: local
    m.lc._spotify = lambda *a: {"is_playing": playing}
    m.think = lambda text, spoken=False: "It is noon, sir."
    m.say = lambda text: None
    try:
        m.voice_loop()
    except Stop:
        pass
    return bool(windows)


def test_a_song_is_not_taken_for_his_next_words():
    assert not _one_command("app_song", "Resuming.")               # 29 Dec: the song that started was written down and answered
    assert not _one_command("app_song2", None, playing=True)       # and a question asked while music plays opens no window
    assert _one_command("app_song3", None)                         # without music he can go on without the wake word


def test_what_is_heard_and_what_is_typed_reach_the_server_apart():
    """The server asks "is that what you want?" before it carries out a trade command it only heard."""
    m = load(os.path.join(APP, "jarvis_app.py"), "app_spoken")
    sent = []
    m.server_link.ensure_tunnel, m.server_link.port_open = lambda: None, lambda: True
    m.server_link.requests = types.SimpleNamespace(post=lambda url, json, timeout: sent.append(json) or types.SimpleNamespace(
        json=lambda: {"reply": "*Fine*, sir."}))
    assert m.server_link.think("trade kapat") == "Fine, sir." and m.server_link.think("trade kapat", spoken=True)
    assert [d["via"] for d in sent] == ["pc", "pc-voice"]
    m.lc.handle = lambda text: None
    m.think = lambda text, spoken=False: sent.append((text, spoken)) or "Fine, sir."
    m.run_text("trade durum")
    assert sent[-1] == ("trade durum", False)


def test_a_short_yes_to_his_question_is_heard():
    import numpy as np
    m = load(os.path.join(APP, "jarvis_app.py"), "app_yes")

    class Stop(BaseException):
        pass
    m.ensure_tunnel = m.open_stream = lambda: None
    m.audio_mod.wake_model_class = lambda: lambda **k: None
    m.audio_mod.wake_model_present = lambda: True
    m.audio_mod.stream = types.SimpleNamespace(read=lambda n: (np.full((n, 1), 0.01, dtype=np.float32), None))
    m.STATE.update(listening=True, busy=False, follow=False)
    said = ["Trade gir doge.", "Yeah."]
    m.wait_for_wake = lambda: len(said) == 2 or (_ for _ in ()).throw(Stop())
    m.listen = lambda *a, **k: np.full(8000, 0.2, dtype=np.float32)
    m.transcribe = lambda audio, wake=False: said.pop(0)
    m.lc._spotify = lambda *a: {"is_playing": False}
    sent = []
    m.think = lambda text, spoken=False: sent.append((text, spoken)) or ("Yes or no?" if len(sent) == 1 else "Done, sir.")
    m.say = lambda text: None
    try:
        m.voice_loop()
    except Stop:
        pass
    assert sent == [("Trade gir doge.", True), ("Yeah.", True)]


# ---------------------------------------------------------------- was he really called?
def _loop(m, waves, answers, gap=130, score=0.49, says="It is noon, sir."):
    """Runs the listening loop: waves are what the microphone catches one after the other, answers what the server makes of it.
    Returns (what was sent, what was asked of the server)."""
    import numpy as np

    class Stop(BaseException):
        pass
    m.ensure_tunnel = m.open_stream = lambda: None
    m.audio_mod.wake_model_class = lambda: lambda **k: types.SimpleNamespace(
        reset=lambda: None, predict=lambda frame: {"hey_jarvis": score if abs(frame).max() > 3000 else 0.0})
    m.audio_mod.wake_model_present = lambda: True
    quiet = [0.0001] * 60
    blocks = iter(quiet + [v for wave in waves for v in wave + [0.0001] * gap])

    def read(n):
        try:
            return np.full((n, 1), next(blocks), dtype=np.float32), None
        except StopIteration:
            raise Stop from None
    m.audio_mod.stream = types.SimpleNamespace(read=read, read_available=0)
    m.STATE.update(listening=True, busy=False, follow=False)
    sent, asked = [], []
    m.transcribe = lambda audio, wake=False: sent.append((audio, wake)) or answers.pop(0)
    m.think = lambda text, spoken=False: asked.append(text) or says
    m.say = lambda text: None
    m.lc.handle = lambda text: None
    m.lc._spotify = lambda *a: {"is_playing": False}
    try:
        m.voice_loop()
    except Stop:
        pass
    return sent, asked


CALL, GAP, WORDS = [0.05] * 12, [0.0001] * 4, [0.2] * 20


def test_the_seconds_that_woke_him_go_along_with_the_command():
    import numpy as np
    m = load(os.path.join(APP, "jarvis_app.py"), "app_called")
    sent, asked = _loop(m, [CALL + GAP + WORDS], ["Jarvis, what time is it?"])
    audio, wake = sent[0]
    assert wake is True and asked == ["what time is it?"]
    first = audio[:int(2.0 * m.audio_mod.SR)]
    assert np.max(np.abs(first)) > 0.35                       # the call itself, made louder: 0.05 -> 0.4
    assert np.max(np.abs(audio)) == np.float32(0.9)           # and the command, which was louder already
    assert len(audio) > 2.0 * m.audio_mod.SR + 16 * m.audio_mod.BLOCK


def test_talk_in_the_room_that_only_sounded_like_the_call_is_not_answered():
    """29 Dec 14:27: the detector gave 0.49, somebody said "süzül", and Jarvis answered it."""
    m = load(os.path.join(APP, "jarvis_app.py"), "app_not_called")
    sent, asked = _loop(m, [CALL + GAP + WORDS, CALL + GAP + WORDS], ["", "Jarvis, trade durum"])
    assert [w for _, w in sent] == [True, True] and asked == ["trade durum"]


def test_only_the_name_opens_the_window_for_the_question():
    m = load(os.path.join(APP, "jarvis_app.py"), "app_only_name")
    sent, asked = _loop(m, [CALL + GAP + WORDS, WORDS], ["Jarvis.", "saat kaç"], gap=40)
    assert [w for _, w in sent] == [True, False] and asked == ["saat kaç"]


def test_a_clear_call_is_believed_without_asking_the_server():
    """29 Dec 15:47: he called twice, the detector gave 0.94 and 0.92, the server said "not called" and Jarvis stayed silent."""
    m = load(os.path.join(APP, "jarvis_app.py"), "app_clear_call")
    said = ["Yes, I know. Hey Jarvis, what time is it?", "Hey, what time is it?", "Jarvis."]
    sent, asked = _loop(m, [CALL + GAP + WORDS] * 3, said, score=0.92)
    assert [w for _, w in sent] == [False] * 3 and asked == ["what time is it?", "Hey, what time is it?"]
    assert len(sent[0][0]) > 2.0 * m.audio_mod.SR + 16 * m.audio_mod.BLOCK      # the call goes along all the same


@pytest.mark.parametrize("said, over", [
    ("Okay. Thank you, Jarvis.", True), ("Thanks.", True), ("Great, thank you so much for your help, sir", True),
    ("That's all for today", True),
    ("No, that’s it, thanks", True), ("Good night, Jarvis.", True), ("Okay bye bye", True), ("nothing else, thank you", True),
    ("I'm going to bed, good night", True), ("Never mind.", True), ("Teşekkürler, bu kadar.", True), ("tamam kanka sağ ol", True),
    ("İyi geceler Jarvis", True), ("görüşürüz", True), ("Tamamdır, teşekkür ederim, başka bir şey yok", True),
    ("Thanks, and what about ARC?", False), ("okay", False), ("no", False), ("Jarvis", False), ("good job", False), ("", False),
    ("How do you say goodbye in Italian?", False), ("shut down the computer", False), ("should I go to sleep now?", False),
    ("play Thank You by Dido", False), ("yeter mi bu para", False), ("I have enough", False)])
def test_what_ends_a_talk(said, over):
    m = load(os.path.join(APP, "jarvis_app.py"), "app_farewell")
    line = m.farewell(said)
    assert bool(line) is over and (not over or line.endswith("sir.") and len(line) < 30)


@pytest.mark.parametrize("said, after", [
    ("O kadar bilmiyoruz, Jarvis. Teşekkürler şimdilik.", True), ("Yarın 10'da uyandır. Teşekkürler.", True), ("Wake me at ten. Thanks, "
            "Jarvis.", True),
    ("Ya, yaaa. Kapat, Jarvis. Tamam, teşekkürler dedik ya, ya.", True), ("Teşekkürler. Peki yarın ne var?", False),
    ("Thanks. What about ARC?", False), ("Yarın ne var", False), ("", False), ("Teşekkür ettim ona.", False)])
def test_a_goodbye_in_the_last_sentence_ends_it_too(said, after):
    """2 Jan: "I thanked you already!", and he was still listening."""
    assert load(os.path.join(APP, "jarvis_app.py"), "app_ends").ends(said) is after


def test_goodbye_in_his_language():
    m = load(os.path.join(APP, "jarvis_app.py"), "app_goodbye_tr")
    assert m.farewell("Teşekkürler Jarvis.") in ("Rica ederim, sir.", "Ne demek, sir.") and m.farewell("iyi geceler") == "İyi geceler, sir."
    assert m.farewell("Kapat, Jarvis.", True) == "Tamam, sir." and m.farewell("Kapat, Jarvis.") is None        # called, it may be a tab
    assert m.farewell("Tamam kapat", True) == m.farewell("sus") == m.farewell("dinlemeyi kes") == "Tamam, sir."
    assert m.farewell("bilgisayarı kapat", True) is None and m.farewell("close", True) == "Very well, sir."


def test_the_words_that_end_a_talk_are_checked_quickly():
    m = load(os.path.join(APP, "jarvis_app.py"), "app_farewell_speed")
    t0 = time.time()
    assert m.farewell("okay so good good no no thank you " * 2 + "good good good good x") is None
    assert m.farewell("thank you " * 500) is None and time.time() - t0 < 0.5


@pytest.mark.parametrize("thanks", ["Okay. Thank you, Jarvis.", "Thank you."])        # the short one was thrown away as a noise before
def test_after_a_thank_you_he_waits_to_be_called_again(thanks):
    """29 Dec 15:59: thanked, he kept listening and answered a "meow"."""
    m = load(os.path.join(APP, "jarvis_app.py"), "app_thanks")
    noted = []
    m.talk.note = lambda command, reply: noted.append(command) or reply
    sent, asked = _loop(m, [CALL + GAP + WORDS, WORDS, WORDS],
                        ["Jarvis, what time is it?", thanks, ""], gap=40)
    # (this detector is woken by any loud sound; what counts is that the third one had to wake him, it was no follow-up)
    assert [wake for _, wake in sent] == [True, False, True]
    assert asked == ["what time is it?"] and noted == [thanks]


@pytest.mark.parametrize("says, answered", [("What did you get done today, sir?", True), ("It is noon, sir.", False)])
def test_one_word_is_an_answer_to_his_question(says, answered):
    """To "What did you get done?" one says "Redox." Without a question a single word is most often a noise of the room."""
    m = load(os.path.join(APP, "jarvis_app.py"), "app_one_word")
    sent, asked = _loop(m, [CALL + GAP + WORDS, WORDS], ["Jarvis, help me with the exam", "Redox.", ""], gap=40, says=says)
    assert asked == ["help me with the exam"] + ["Redox."] * answered and [wake for _, wake in sent][:2] == [True, False]


def test_a_no_thanks_to_his_question_still_reaches_the_server():
    """"Yes or no?" - "No, thanks": the waiting trade must be cancelled there, then the talk is over."""
    m = load(os.path.join(APP, "jarvis_app.py"), "app_no_thanks")
    m.STATE["asked"] = True
    sent, asked = _loop(m, [CALL + GAP + WORDS, WORDS], ["Jarvis, no, thanks", ""], gap=40)
    assert asked == ["no, thanks"] and [wake for _, wake in sent] == [True, True]


def test_the_result_of_a_position_has_one_sign():
    line = load(os.path.join(APP, "charts.py"), "charts_pnl").pnl_line
    assert line({"pnl": -0.0, "pnl_pct": -0.5}) == ("+0.00 $", "-0.5%", False)
    assert line({"pnl": 1.25, "pnl_pct": 13.7}) == ("+1.25 $", "+13.7%", True)
    assert line({"pnl": -1.89, "pnl_pct": -159.8}) == ("-1.89 $", "-159.8%", False)
    assert line({"pnl": -0.001, "pnl_pct": -0.04}) == ("+0.00 $", "+0.0%", True) and line({}) == ("+0.00 $", "+0.0%", True)


def test_an_old_call_is_not_sent_again():
    import numpy as np
    m = load(os.path.join(APP, "jarvis_app.py"), "app_old_call")
    m.audio_mod.oww = types.SimpleNamespace(reset=lambda: None, predict=lambda frame: {"hey_jarvis": 0.9})
    m.audio_mod.stream = types.SimpleNamespace(read=lambda n: (np.full((n, 1), 0.05, dtype=np.float32), None))
    m.audio_mod._woken_by.extend([np.full(800, 0.3, dtype=np.float32)] * 40)
    m.STATE["listening"] = True
    m.wait_for_wake()
    assert len(m.audio_mod._woken_by) < 5 and max(float(b.max()) for b in m.audio_mod._woken_by) < 0.06


@pytest.mark.parametrize("answer, wake, text", [
    ({"called": True, "text": "Jarvis, hi"}, True, "Jarvis, hi"), ({"called": False, "text": "", "heard": "x y"}, True, ""),
    ({"text": "hello there"}, True, "hello there"), ({"text": "hello there"}, False, "hello there")])
def test_the_server_is_asked_whether_he_was_called(monkeypatch, answer, wake, text):
    import numpy as np
    m = load(os.path.join(APP, "jarvis_app.py"), "app_ask_called")
    sent, lines = [], []
    monkeypatch.setattr(m.server_link, "server_call", lambda path, payload, timeout: sent.append(payload) or answer)
    monkeypatch.setattr(m.server_link, "log", lambda *a: lines.append(" ".join(map(str, a))))
    assert m.server_link.transcribe(np.zeros(8000, dtype=np.float32), wake=wake) == text
    assert sent[0]["wake"] is wake and any("not called" in line for line in lines) == (answer.get("called") is False)
