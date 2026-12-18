"""Laptop commands: the cleaned-up local_commands.py must understand exactly what the old one did (except that
"wake up" no longer opens the removed Slack), greet the same way, and stay silent for WhatsApp commands."""
import importlib.util
import os
import sys
import tempfile

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
NEW = os.path.join(HERE, "..", "local_commands.py")
OLD = os.environ.get("OLD_LOCAL_COMMANDS")          # the version before the cleanup, for the comparison test

PHRASES = [
    "pause", "stop the music", "resume", "continue", "play music", "next", "skip the song", "previous", "last song",
    "volume 40", "set volume to 75 percent", "volume 30%", "louder", "turn it down", "volume up",
    "play get lucky on spotify", "spotify play blinding lights", "play uzi dene", "put on lose yourself",
    "play despacito on youtube", "youtube play lo-fi beats", "open youtube music video", "search youtube for cats",
    "open tradingview", "open bingx", "open calculator", "open gmail", "open some unknown song",
    "OpenMertcan Bahar", "playUzi", "peace", "paws", "presume", "next one", "pase", "skipp",
    "durdur", "müziği durdur", "devam et", "sonraki şarkı", "geç", "önceki", "sesi aç", "sesi kıs",
    "sesi 40 yap", "sesi düşür", "ses yüzde 20", "anarchy high çal", "uzi'yi çalar mısın", "çal: blok3 sokak",
    "youtube aç", "tradingview'i aç", "what's the weather", "remind me to study", "hello jarvis",
    "wake up jarvis",
]
FIXED = {"OpenMertcan Bahar"}      # speech recognition glued a capitalised verb to the name


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    calls = []
    mod.spotify_play = lambda q: calls.append(("spotify", q)) or "spotify"
    mod.youtube_play = lambda q: calls.append(("youtube", q)) or "youtube"
    mod._control = lambda a, v=None: calls.append(("control", a, v)) or "control"
    mod.open_target = lambda n: calls.append(("open", n)) or "open"
    mod.webbrowser = type(sys)("fake_webbrowser")             # own fake per module (the real one is shared)
    mod.webbrowser.open = lambda url: calls.append(("browser", url))
    mod.time.sleep = lambda s: None
    mod._say_now = lambda t: None
    return mod, calls


def run(mod, calls, phrase):
    del calls[:]
    reply = mod.handle(phrase)
    return reply, list(calls)


def test_new_file_has_no_layered_patches():
    src = open(NEW, encoding="utf-8").read()
    assert "_orig_" not in src and "greetings v2" not in src and "slack" not in src.lower()
    assert src.index("def handle(") < src.index('if __name__ == "__main__":')   # usable when run directly


@pytest.mark.skipif(not OLD, reason="set OLD_LOCAL_COMMANDS to the old file to compare")
def test_same_understanding_as_before():
    new, nc = load(NEW, "lc_new")
    old, oc = load(OLD, "lc_old")
    for p in PHRASES:
        a, b = run(new, nc, p), run(old, oc, p)
        if p in FIXED:                                # fixed on purpose: the old version did nothing here
            assert b == (None, []) and a[1], p
            continue
        if p.startswith("wake up"):                  # only difference on purpose: Slack is gone
            assert [c for c in b[1] if c != ("open", "slack")] == a[1], p
            continue
        assert a == b, p


def test_examples():
    m, c = load(NEW, "lc_ex")
    assert run(m, c, "sesi 40 yap")[1] == [("control", "volume", 40)]
    assert run(m, c, "uzi'yi çalar mısın")[1] == [("spotify", "uzi")]
    assert run(m, c, "play despacito on youtube")[1] == [("youtube", "despacito")]
    assert run(m, c, "OpenMertcan Bahar")[1] == [("open", "Mertcan Bahar")]
    assert run(m, c, "what's the weather") == (None, [])              # goes to the server instead
    assert run(m, c, "wake up")[1] == [("open", "tradingview"), ("open", "bingx")]


def test_greetings_first_then_later_and_quiet_from_whatsapp(tmp_path):
    m, _ = load(NEW, "lc_greet")
    said = []
    m._say_now = None                                    # use the real one with a fake say()
    spec = importlib.util.spec_from_file_location("lc_greet2", NEW)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.GREET_FILE = str(tmp_path / "greet.json")
    fake_main = type(sys)("jarvis_app")
    fake_main.say = said.append
    sys.modules["jarvis_app"] = fake_main
    saved_main = sys.modules.get("__main__")
    sys.modules["__main__"] = fake_main
    try:
        m._greet("music", "Welcome home, sir.", m.MUSIC_LATER)
        m._greet("music", "Welcome home, sir.", m.MUSIC_LATER)
        m._greet("wake", "Good morning, sir.", m.WAKE_LATER)
        assert said[0] == "Welcome home, sir." and said[1] in m.MUSIC_LATER and said[2] == "Good morning, sir."
        m.QUIET.on = True
        m._greet("wake", "Good morning, sir.", m.WAKE_LATER)
        assert len(said) == 3                            # WhatsApp commands never speak on the PC
    finally:
        sys.modules["__main__"] = saved_main
        sys.modules.pop("jarvis_app", None)


def test_errors_become_a_polite_reply():
    m, _ = load(NEW, "lc_err")

    def boom(a, v=None):
        raise ValueError("spotify exploded")

    m._control = boom
    assert m.handle("pause") == "Something went wrong with that command, sir."


def test_files_from_whatsapp_are_saved_only_in_downloads_and_never_overwrite(tmp_path):
    sys.modules.setdefault("mss", type(sys)("mss"))
    spec = importlib.util.spec_from_file_location("pc_remote_t", os.path.join(HERE, "..", "pc_remote.py"))
    pr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pr)
    d = tmp_path / "Downloads"
    a = pr.save_download("notes.pdf", b"1", str(d))
    b = pr.save_download("notes.pdf", b"2", str(d))
    assert os.path.basename(a) == "notes.pdf" and os.path.basename(b) == "notes (1).pdf"
    assert open(a, "rb").read() == b"1"                           # the first one is untouched
    for evil in ("..\\..\\Windows\\evil.exe", "../../etc/passwd", "C:\\Users\\x\\a.txt", "con:..."):
        p = pr.save_download(evil, b"x", str(d))
        assert os.path.dirname(p) == str(d), evil                  # always inside Downloads
