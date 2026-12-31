"""Phone calls: "call me" rings, what he says on the phone goes the same way as every spoken message, and nothing he says there
moves money without his "yes". (The call itself is tested where it is written: call/*_test.go.)"""
import http.server
import json
import os
import re
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis import brain, llm, registry, spoken  # noqa: E402
from jarvis.skills import phone, voice  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
CALL = next((p for p in (os.path.join(HERE, "..", "call"), os.path.join(HERE, "..", "..", "call")) if os.path.isdir(p)), None)


@pytest.fixture(autouse=True)
def every_skill():
    registry.load()


@pytest.fixture
def line(monkeypatch):
    """The calling program, as call/main.go answers. .state and .answer can be changed; .said is what it was given to say."""
    class Line:
        state, answer, said, told = {"connected": True, "calling": False}, {"answered": True}, [], []

    ln = Line()
    ln.said, ln.told = [], []

    class H(http.server.BaseHTTPRequestHandler):
        def _send(self, d):
            b = json.dumps(d).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            self._send(ln.state)

        def do_POST(self):
            ln.said.append(json.loads(self.rfile.read(int(self.headers["Content-Length"])))["say"])
            self._send(ln.answer)

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(phone, "URL", "http://127.0.0.1:%d" % srv.server_port)
    monkeypatch.setattr(phone, "_notify", [ln.told.append])
    yield ln
    srv.shutdown()
    srv.server_close()


def _soon(check):
    for _ in range(100):
        if check():
            return True
        time.sleep(.02)
    return False


@pytest.mark.parametrize("text", ["call me", "Call me.", "Jarvis, call me please", "can you call me now?", "give me a call", "ring me",
                                  "call me on whatsapp", "call me back", "hey jarvis call me", "beni ara", "Beni arar mısın?",
                                  "jarvis beni bi ara", "beni arasana kanka"])
def test_call_me(line, text):
    reply = brain.ask(text, store=False)
    assert reply in ("Calling you, sir.", "Arıyorum efendim.") and _soon(lambda: line.said), reply
    assert (reply == "Arıyorum efendim.") == ("beni" in text.lower()) == ("efendim" in line.said[0]) and not line.told


@pytest.mark.parametrize("text", ["call me at five", "call me sir", "call me when the trade closes", "who called me", "beni aradı mı",
                                  "can you call my mother", "beni arama", "call me crazy but I like it", "beni neden aradın",
                                  "search for a call centre"])
def test_what_is_no_wish_for_a_call(text):
    assert not phone.CALL_ME.match(text)


def test_when_it_cannot_ring(line, monkeypatch):
    line.state = {"connected": True, "calling": True}
    assert "already" in brain.ask("call me", store=False)
    line.state = {"connected": False, "calling": False}
    assert "not connected" in brain.ask("call me", store=False) and "bağlı değilim" in brain.ask("beni ara", store=False)
    line.state = {"connected": True, "calling": False}
    assert "on the phone already" in brain.ask("call me", store=False, via="call") and not line.said
    for why, told in (("he did not answer", False), ("timeout", False), ("rejected", False), ("usync returned no LID", True),
                      ("not connected to WhatsApp", True)):
        line.answer, line.said, line.told[:] = {"answered": False, "why": why}, [], []
        assert "Calling" in brain.ask("call me", store=False) and _soon(lambda: line.said)
        assert _soon(lambda: line.told) if told else not _soon(lambda: line.told), why
    monkeypatch.setattr(phone, "URL", "http://127.0.0.1:9")
    assert "not running" in brain.ask("call me", store=False) and phone.ring("Hello")[0] is False


def test_he_knows_that_he_is_on_the_phone(monkeypatch):
    seen = []
    monkeypatch.setattr(llm, "run", lambda contents, **k: seen.append((contents, k)) or llm.Result("Fine, sir.", [], "m"))
    brain.ask("how are you", store=False, via="call")
    brain.ask("how are you", store=False, via="pc-voice")
    notes = [[p.text for p in c[-1].parts if (p.text or "").startswith("(Channel:")] for c, _ in seen]
    assert notes == [[brain.CALL_NOTE], [brain.PC_NOTE]] and seen[0][1] == seen[1][1]           # and he answers as fast as on the laptop


def test_a_trade_command_on_the_phone_is_asked_back(monkeypatch):
    done = []
    monkeypatch.setattr(spoken, "_order", lambda t: ("trade kapat DOGE", "close the DOGE trade") if "doge" in t.lower() else (None, None))
    monkeypatch.setattr(registry, "COMMANDS", [(re.compile("^trade kapat (?P<sym>DOGE)$"), lambda t, m: done.append(t) or "Closed.")])
    spoken._asked.clear()
    assert "Yes or no?" in brain.ask("close doge", store=False, via="call") and not done
    monkeypatch.setattr(brain, "answer", lambda *a, **k: "Hm?")
    assert brain.ask("yes", store=False) == "Hm?" and not done                          # a yes written elsewhere is no answer to it
    assert brain.ask("yes", store=False, via="call") == "Closed." and done == ["trade kapat DOGE"]


def test_the_phone_gets_its_own_sound(monkeypatch, tmp_path):
    made = []
    monkeypatch.setattr(voice, "CACHE_DIR", str(tmp_path / "c"))
    monkeypatch.setattr(voice, "voice", lambda: "edge:x")
    monkeypatch.setattr(voice, "_make", lambda text, v, fmt, strict: made.append(fmt) or (fmt.encode(), v))
    for fmt in ("call", "wav", "ogg", None, "mp3"):
        d = voice._route_tts({"text": "Hello, sir.", "fmt": fmt})
        assert ("%s_b64" % (fmt if fmt in ("call", "wav") else "ogg")) in d
    assert made == ["call", "wav", "ogg"]
    ran = []
    monkeypatch.undo()
    monkeypatch.setattr(voice.subprocess, "run",
                        lambda args, **k: ran.append(args) or open(args[-1], "wb").close() if args[0] == "ffmpeg" else None)
    for fmt, rate in (("call", "16000"), ("wav", "24000")):
        voice._make("Hello", "edge:x", fmt, False)
        assert ran[-1][ran[-1].index("-ar") + 1] == rate and ran[-1][-1].endswith(".wav")


def _read(*path):
    with open(os.path.join(*path), encoding="utf-8") as f:
        return f.read()


@pytest.mark.skipif(CALL is None, reason="the calling program is not here")
def test_both_programs_mean_the_same_door():
    """The port and the words that go through it are written down in two languages."""
    main, br, ears = (_read(CALL, n) for n in ("main.go", "brain.go", "ears.go"))
    port = re.search(r"127\.0\.0\.1:(\d+)", phone.URL).group(1)
    assert '"127.0.0.1:%s"' % port in main and '"POST /call"' in main and '"GET /state"' in main
    assert '"via": "call"' in br and '"fmt": "call"' in br and voice.RATES["call"] == re.search(r"Rate\s+= (\d+)", ears).group(1)
    jarvis = os.path.join(HERE, "..", "jarvis")
    others = _read(jarvis, "notify.py") + _read(jarvis, "config.py") + _read(jarvis, "skills", "pc.py")
    assert port not in others                                       # 8765 is Jarvis, 8767 the bridge, 8768 the way to the laptop
