"""jarvis_app.py after removing dead code (old Kokoro/Whisper leftovers): it must still load, and its text
helpers must behave exactly like before. Qt, the microphone and Windows sounds are faked so this runs anywhere."""
import importlib.util
import os
import sys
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


def load(path, name):
    _fake_env()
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
    src = open(os.path.join(APP, "jarvis_app.py"), encoding="utf-8").read()
    assert not __import__("re").search(r"\d+\.\d+\.\d+\.\d+", src.replace("127.0.0.1", "").replace("203.0.113.10", ""))   # no real IPs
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
