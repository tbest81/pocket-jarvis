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
OLD = os.environ.get("OLD_JARVIS_APP")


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
    for name in ("PySide6", "PySide6.QtCore", "PySide6.QtGui", "PySide6.QtWidgets", "sounddevice", "winsound",
                 "jarvis_orb", "pc_remote"):
        sys.modules[name] = _fake_module(name)
    sys.path.insert(0, APP)


LAPTOP_MODULES = ("instance", "common", "speech_text", "server_link", "audio", "bubble", "jarvis_hud", "local_commands")


def load(path, name):
    _fake_env()
    for m in LAPTOP_MODULES:                      # fresh copies, so settings are read again for every test
        sys.modules.pop(m, None)
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SAMPLES = ["Hello there", "**Bold** answer, sir, with text.", "Price is $45,000!", "Done, sir.", "ok?", "",
           "prize of aeternium ATH", "what's the price of eterium", "bitcoin price", "play the reminder please",
           "the weather today", "close the document", "clear that doc please", "yes", "evet", "no thanks",
           "pause", "next song", "Jarvis, what time", "jervis play music"]


def test_app_loads_without_dead_code():
    m = load(os.path.join(APP, "jarvis_app.py"), "app_new")
    for dead in ("beep", "_voice_cfg", "HOTWORDS", "PROMPT", "HOT_OK", "EXTRA_OK", "CURRENT_LANG", "difflib"):
        assert not hasattr(m, dead), dead
    assert "jarvis_orb" not in open(os.path.join(APP, "jarvis_app.py"), encoding="utf-8").read()


@pytest.mark.skipif(not OLD, reason="set OLD_JARVIS_APP to compare")
def test_text_helpers_unchanged():
    new = load(os.path.join(APP, "jarvis_app.py"), "app_new2")
    old = load(OLD, "app_old")
    for s in SAMPLES:
        assert new._speakable(s) == old._speakable(s), s
        assert new._fix_misheard(s) == old._fix_misheard(s), s
        for rx in ("CLOSE_DOC_RE", "YES_NO_RE", "SHORT_CMD_RE", "WAKE_RE", "NONSPEECH"):
            assert bool(getattr(new, rx).search(s)) == bool(getattr(old, rx).search(s)), (rx, s)
        assert new._tts_chunks(s) == old._tts_chunks(s), s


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
    for f in ("common", "speech_text", "server_link", "audio", "bubble", "instance", "jarvis_app"):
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
