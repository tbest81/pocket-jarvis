"""Phone calls: "call me" rings, what he says on the phone goes the same way as every spoken message, and nothing he says there
moves money without his "yes". (The call itself is tested where it is written: call/*_test.go.)"""
import base64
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


@pytest.fixture
def ears(monkeypatch):
    """Two listeners: .first is (words, how sure), .second the words (or how long it takes, or what goes wrong)."""
    class Ears:
        first, second, prompts = ("", None), "", []
    e = Ears()
    e.prompts = []
    monkeypatch.setattr(voice.scribe, "chosen", lambda: "scribe")
    monkeypatch.setattr(voice.scribe, "heard", lambda audio, mime, music=True: e.first if not music else pytest.fail("with the artists"))

    def second(part, asked, seconds):
        e.prompts.append(asked)
        if isinstance(e.second, float):
            time.sleep(e.second)
            return "too late"
        if isinstance(e.second, Exception):
            raise e.second
        return e.second
    monkeypatch.setattr(voice, "_written", second)
    monkeypatch.setattr(voice, "PATIENT", .3)
    spoken._twice.clear()
    return e


def _hear(seconds=2.0):
    sound = base64.b64encode(b"x" * int(32000 * seconds)).decode()
    return voice._route_transcribe({"audio_b64": sound, "mime": "audio/wav", "via": "call"})["text"]


def test_a_short_sentence_is_heard_twice(ears, monkeypatch):
    """31 Dec, the first call: "Yani, nasıl?" and "Not my Jarvis." were written down, and he had said neither."""
    row = {"t": time.time() - 20, "u": "Yarın hava nasıl?", "a": "Yarın 1 ile 7 derece.", "via": "call"}
    monkeypatch.setattr(brain, "talk", lambda n=10: [row])
    ears.first, ears.second = ("Yani, nasıl?", .7), "Yarın nasıl?"
    assert _hear() == "Yarın nasıl?" and spoken.other_reading("Yarın nasıl?") == "Yani, nasıl?"
    assert "Yarın hava nasıl?" in ears.prompts[0] and "1 ile 7 derece" in ears.prompts[0]
    ears.first, ears.second = ("Not my Jarvis.", .9), "Tamam, Jarvis."
    assert _hear() == "Tamam, Jarvis." and spoken.other_reading("Tamam, Jarvis.") == "Not my Jarvis."
    ears.first, ears.second = ("Rain tomorrow?", .9), "rain tomorrow"
    spoken._twice.clear()
    assert _hear() == "Rain tomorrow?" and spoken.other_reading("Rain tomorrow?") is None               # they agree


def test_when_the_second_is_not_believed(ears):
    for second in ("", "<none>", RuntimeError("busy"), .6):
        ears.first, ears.second = ("Lights on.", .9), second
        assert _hear() == "Lights on." and spoken.other_reading("Lights on.") is None, second
    ears.first, ears.second = ("", None), "Hello"
    assert _hear() == ""                                                                    # nothing was said
    for plain in ("Goodbye, Jarvis.", "Yes.", "Tamam, Jarvis.", "No, no.", "Teşekkürler."):
        ears.first, ears.second = (plain, .5), "something else"
        assert _hear() == plain
    ears.prompts.clear()
    ears.first, ears.second = ("Can you tell me all my exams, please?", .95), "no"
    assert _hear(5) == "Can you tell me all my exams, please?" and not ears.prompts          # long and sure: no second one is asked
    ears.first, ears.second = ("Can you tell me all my eggs, please?", .6), "Can you tell me all my exams, please?"
    assert _hear(5) == "Can you tell me all my exams, please?"


def test_the_second_can_move_no_money(ears, monkeypatch):
    monkeypatch.setattr(spoken, "_known", lambda: ["DOGE-USDT"])
    monkeypatch.setitem(spoken._asked, "call", ("trade kapat DOGE", time.time()))
    for first, second in (("Just.", "Yes."), ("Yap mı.", "Evet, yap."), ("Great cup.", "trade kapat DOGE"), ("Okay dogs.", "close DOGE")):
        ears.first, ears.second = (first, .4), second
        assert _hear() == first and spoken.other_reading(first) == second
    assert spoken.waiting("call") and not spoken.waiting("wa")
    spoken._asked["call"] = ("trade kapat DOGE", time.time() - 2 * spoken.WAIT)
    ears.first, ears.second = ("Just.", .4), "Yes."
    assert _hear() == "Yes."                                         # no question stands, so it says yes to nothing


def test_the_model_is_told_both(monkeypatch):
    seen = []
    monkeypatch.setattr(llm, "run", lambda contents, **k: seen.append(contents) or llm.Result("Fine, sir.", [], "m"))

    def told():
        return [p.text for p in seen[-1][-1].parts]
    spoken.heard_twice("Jarvis, how is the lamp", "Tamam, kapat")
    brain.ask("Jarvis, how is the lamp", store=False, via="call")
    assert brain.TWO_NOTE % "Tamam, kapat" in told() and brain.IN_ENGLISH not in told()       # each would want another language
    spoken.heard_twice("How is the lamb", "How is the lamp")
    brain.ask("How is the lamb", store=False, via="call")
    assert brain.TWO_NOTE % "How is the lamp" in told() and brain.IN_ENGLISH in told()
    for text, via in (("How is the lamb", None), ("How is the cow", "call")):
        brain.ask(text, store=False, via=via)
        assert not any((t or "").startswith("(Two machines") for t in told())
    spoken._twice["t"] -= 60
    brain.ask("How is the lamb", store=False, via="call")
    assert not any((t or "").startswith("(Two machines") for t in told())


def test_how_sure_it_is(monkeypatch):
    s = voice.scribe
    assert s._sure({}) is None and s._sure({"words": [{"text": "a"}]}) is None
    words = [{"type": "word", "logprob": 0.0}, {"type": "spacing", "logprob": -9}, {"type": "word", "logprob": -0.2}]
    assert s._sure({"words": words}) == pytest.approx(.905, abs=.01)
    assert set(s._names()) - set(s._names(music=False)) == set(s.ARTISTS) and "trade durum" in s._names(music=False)
