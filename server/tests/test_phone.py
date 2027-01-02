"""Phone calls: "call me" rings, what he says on the phone goes the same way as every spoken message, and nothing he says there
moves money without his "yes". (The call itself is tested where it is written: call/*_test.go.)"""
import base64
import datetime
import http.server
import json
import os
import re
import sys
import threading
import time
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis import brain, config, llm, registry, spoken, storage  # noqa: E402
from jarvis.skills import phone, reminders, school, voice  # noqa: E402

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
    assert reply in ("Calling you, sir.", "Arıyorum, sir.") and _soon(lambda: line.said), reply
    assert (reply == "Arıyorum, sir.") == ("beni" in text.lower()) == (", sir" in line.said[0] and "ı" in line.said[0]) and not line.told


@pytest.mark.parametrize("text", ["call me at five", "call me sir", "call me when the trade closes", "who called me", "beni aradı mı",
                                  "can you call my mother", "beni arama", "don't call me", "call me crazy but I like it",
                                  "beni neden aradın", "search for a call centre"])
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
                      ("not connected to WhatsApp", True), ("there is a call already", False)):
        rang = why in ("he did not answer", "timeout", "rejected")
        line.answer, line.said, line.told[:] = {"answered": False, "rang": rang, "why": why}, [], []
        assert "Calling" in brain.ask("call me", store=False) and _soon(lambda: line.said)
        assert _soon(lambda: line.told) if told else not _soon(lambda: line.told), why
    line.answer = {"answered": False, "why": "he did not answer"}
    assert phone.ring("Hello", "a test")[2] is True                    # the program before 31 Dec, 21:30 does not say that it has rung
    monkeypatch.setattr(phone, "URL", "http://127.0.0.1:9")
    assert "not running" in brain.ask("call me", store=False) and phone.ring("Hello", "a test")[::2] == (False, False)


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

    def second(part, asked, seconds, hedge=9):
        assert hedge < 1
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
    ears.first, ears.second = ("Not my Jarvis.", None), "Tamam, Jarvis."
    assert _hear() == "Tamam, Jarvis." and spoken.other_reading("Tamam, Jarvis.") == "Not my Jarvis."
    ears.first, ears.second = ("Rain tomorrow?", .7), "rain tomorrow"
    spoken._twice.clear()
    assert _hear() == "Rain tomorrow?" and spoken.other_reading("Rain tomorrow?") is None               # they agree


def test_when_the_second_is_not_believed(ears):
    for second in ("", "<none>", RuntimeError("busy"), .6):
        ears.first, ears.second = ("Lights on.", .8), second
        assert _hear() == "Lights on." and spoken.other_reading("Lights on.") is None, second
    ears.first, ears.second = ("", None), "Hello"
    assert _hear() == ""                                                                    # nothing was said
    for plain in ("Goodbye, Jarvis.", "Yes.", "Tamam, Jarvis.", "No, no.", "Teşekkürler."):
        ears.first, ears.second = (plain, .5), "something else"
        assert _hear() == plain
    ears.prompts.clear()
    for right in ("Can you tell me all my exams, please?", "Peki öbür gün?"):                 # 31 Dec: for this one he waited a second
        ears.first, ears.second = (right, .94), "no"
        assert _hear() == right and not ears.prompts                                         # sure: no second one is asked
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


# ---------------------------------------------------------------- a reminder he has not seen
@pytest.fixture
def day(line, monkeypatch):
    """A clock, a WhatsApp and a laptop: .at() goes to that many minutes after the reminder; .rings is what was said on the phone."""
    from jarvis.skills import activity

    class Day:
        start = datetime.datetime(2027, 1, 5, 15, 0, tzinfo=config.TZ).timestamp()
        now, answers, rings, sent = start, [], [], []

        def at(self, minutes):
            self.now = self.start + 60 * minutes
            reminders._tick(types.SimpleNamespace(notify=self.sent.append))
            reminders._follow(self.now)
            assert _soon(lambda: not reminders._ringing.locked())
            return len(self.rings)

        def item(self, **more):
            storage.save(reminders.REM, [{"id": 1, "when": datetime.datetime.fromtimestamp(self.start, config.TZ).isoformat(),
                                          "text": "buy milk", "sent": False, **more}])
    d = Day()
    d.answers, d.rings, d.sent = [], [], []
    monkeypatch.setattr(reminders.time, "time", lambda: d.now)
    monkeypatch.setattr(reminders, "_now", lambda: datetime.datetime.fromtimestamp(d.now, config.TZ))
    monkeypatch.setattr(phone, "ring", lambda say, why: d.rings.append(say) or (
        d.answers.pop(0) if d.answers else (False, "he did not answer", True)))
    monkeypatch.setattr(brain, "talk", lambda n=10: [])
    monkeypatch.setattr(brain, "note", lambda *a: None)
    monkeypatch.setattr(activity, "_load", lambda: {"days": {}})
    line.state = {"connected": True, "calling": False, "read": d.start - 3600}
    storage.write_text(phone.OFF, "")
    yield d
    storage.save(reminders.REM, [])
    storage.write_text(phone.OFF, "")


def test_a_reminder_he_has_not_seen_rings(day):
    day.item()
    assert [day.at(m) for m in (0, 1, 3.9)] == [0, 0, 0] and day.sent == ["Reminder, sir: buy milk"]
    assert day.at(4.1) == 1 and day.rings == ["Sir, you have not seen my message, so I am calling: buy milk."]
    assert [day.at(m) for m in (5, 9.9, 10.2, 11, 30, 50)] == [1, 1, 2, 2, 2, 2]                # once more after six minutes, then never
    day.item()
    day.rings.clear()
    day.answers = [(True, "", True)]
    assert [day.at(m) for m in (0, 4.1, 12, 30)] == [0, 1, 1, 1]                                 # he answered: told is told


def test_what_counts_as_seen(day, line, monkeypatch):
    from jarvis.skills import activity
    day.item()
    day.at(0)
    line.state["read"] = day.start + 100                                                       # the blue ticks
    assert day.at(4.1) == 0
    line.state["read"] = day.start - 9
    assert day.at(6) == 0                                                                      # and it stays seen
    day.item()
    day.at(0)
    monkeypatch.setattr(brain, "talk", lambda n=10: [{"t": day.start + 60, "via": "wa"}])      # he wrote something
    assert day.at(4.1) == 0
    monkeypatch.setattr(brain, "talk", lambda n=10: [{"t": day.start + 60, "via": "call"}])    # that was the call about another one
    day.item()
    assert [day.at(0), day.at(4.1)] == [0, 1]
    day.rings.clear()
    monkeypatch.setattr(brain, "talk", lambda n=10: [{"t": day.start - 60, "via": "wa"}])
    day.item()
    day.at(0)
    monkeypatch.setattr(activity, "_load", lambda: {"days": {activity._day(day.start): [[day.start - 900, day.start + 200, "web", "x"]]}})
    assert day.at(4.1) == 0                                                                    # he sits at the laptop
    monkeypatch.setattr(activity, "_load", lambda: {"days": {activity._day(day.start): [[day.start - 900, day.start - 300, "web", "x"]]}})
    for state in ({"connected": True, "read": 0}, {"connected": True}):                        # never a blue tick: nobody can tell
        line.state = state
        day.item()
        assert [day.at(0), day.at(4.1)] == [0, 0]
    line.state = {"connected": True, "read": day.start - 9}
    day.item()
    assert [day.at(0), day.at(4.1)] == [0, 1]


def _set(monkeypatch, clock, said, when, call=True):
    """What set_reminder answers at that time of 31 Dec to what the model made of his words, and when it would ring."""
    h, m, s = map(int, clock.split(":"))
    now = datetime.datetime(2026, 12, 31, h, m, s, tzinfo=config.TZ)
    monkeypatch.setattr(reminders, "_now", lambda: now)
    monkeypatch.setitem(brain.CURRENT.__dict__, "text", said)
    storage.save(reminders.REM, [])
    out = reminders.set_reminder(when, "buy milk", call)
    items = storage.load(reminders.REM, [])
    return out, (datetime.datetime.fromisoformat(items[0]["when"]) - now).total_seconds() if items else None


def test_he_is_rung_out_of_bed(monkeypatch):
    class Nine(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2027, 1, 6, 9, 0, tzinfo=tz)
    monkeypatch.setattr(phone.datetime, "datetime", Nine)
    exam = {"title": "Chemistry exam", "days": 0, "timed": True, "ts": datetime.datetime(2027, 1, 6, 11, 30, tzinfo=config.TZ).timestamp()}
    monkeypatch.setattr(school, "upcoming", lambda exams: [exam] if exams else [])
    monkeypatch.setattr(school.time, "time", lambda: exam["ts"] - 9000)
    assert phone.words({"text": "uyandırma", "call": True}) == "Günaydın efendim. Saat 9:00, kalkma vakti. Bugün: Chemistry exam 11:30."
    monkeypatch.setattr(school, "upcoming", lambda exams: 1 / 0)
    assert phone.words({"text": "Wake up", "call": True}) == "Good morning, sir. It is 9:00, time to get up."
    assert phone.words({"text": "x", "call": True, "tr": True}) == "Efendim, bu saatte aramamı istemiştiniz: x."


def test_in_a_minute_is_not_tomorrow(monkeypatch):
    """31 Dec, 21:28: he asked on the laptop to be called in a minute, nothing rang, and the call came on 1 Jan at 21:28."""
    out, away = _set(monkeypatch, "21:28:04", "call me in a minute and say buy milk", "2026-12-31T21:28")
    assert away == 0 and "(today, 0 min from now)" in out
    for said in ("call me in a minute", "call me in two minutes and say milk", "2 dk sonra beni ara", "bi dakika sonra ara",
                 "1 dakikaya ara beni", "yarım saat sonra ara", "in half an hour call me", "in 1.5 hours", "remind me in 5min"):
        out, away = _set(monkeypatch, "21:28:04", said, "2027-01-01T21:28")
        assert away is None and "Call this again with when=\"+" in out, said
    assert _set(monkeypatch, "21:28:04", "call me in two minutes", "+2")[1] == 120
    out, away = _set(monkeypatch, "23:30:00", "call me in an hour", "+60")
    assert away == 3600 and "(the coming night, 60 min from now)" in out
    for said in ("call me at 21:28", "21:28 de ara"):
        out, away = _set(monkeypatch, "21:28:04", said, "2027-01-01T21:28")
        assert away is None and "ask him whether he means tomorrow" in out
        assert out.startswith("FAILED")                                  # so "I have set it, sir" is not let through (test_brain.py)
    assert "Do not take another day" in _set(monkeypatch, "21:28:04", "call me at 21:20", "2026-12-31T21:20")[0]


def test_a_time_he_did_mean_is_taken(monkeypatch):
    for said, when in (("call me tomorrow at 21:28", "2027-01-01T21:28"), ("yarın 21:28 de ara", "2027-01-01T21:28"),
                       ("wake me up at 7", "2027-01-01T07:00"), ("yes tomorrow", "2027-01-01T21:20"), ("yes", "2027-01-01T21:20"),
                       ("i have a meeting in 2 hours, remind me 15 minutes before", "2026-12-31T23:13"),
                       ("i have a meeting in 2 hours, remind me an hour after that", "2027-01-01T00:28"),
                       ("my pizza comes in 20 min, and in 15 hours call me", "2027-01-01T12:28"),
                       ("sabah 7 de uyandır", "2027-01-01T07:00"),
                       ("in 2 hours my bus leaves, and on monday at 9 remind me of the exam", "2027-01-04T09:00"),
                       ("2 ocak 21:00 hatırlat", "2027-01-02T21:00"), ("", "2027-01-01T21:20")):
        out, away = _set(monkeypatch, "21:28:04", said, when)
        assert away and out.startswith("Reminder 1 set for " + when[:10]), (said, out)
    for bad in ("+", "+x", "soon", "+nan", "+1e99", ""):
        assert _set(monkeypatch, "21:28:04", "x", bad)[1] is None, bad


def test_when_he_wants_no_calls(day):
    assert "ararım" in brain.ask("beni arayabilirsin", store=False)
    for text in ("don't call me", "beni arama", "Jarvis, beni bir daha arama", "stop calling me please"):
        storage.write_text(phone.OFF, "")
        brain.ask(text, store=False)
        assert storage.read_text(phone.OFF).strip() == "off", text
    day.item()
    assert [day.at(0), day.at(5)] == [0, 0]
    day.item(call=True)
    assert day.at(0) == 1                                                                      # this one he asked for
    assert "call when you have not seen" in brain.ask("you can call me again", store=False) and not storage.read_text(phone.OFF).strip()


def test_the_night_is_quiet(day, line):
    day.start = datetime.datetime(2027, 1, 5, 2, 30, tzinfo=config.TZ).timestamp()
    line.state["read"] = day.start - 9
    day.item()
    assert [day.at(m) for m in (0, 5, 40)] == [0, 0, 0]
    day.item(call=True)
    assert [day.at(m) for m in (0, 3.1, 6.3)] == [1, 2, 3]


def test_what_is_long_past_does_not_ring(day):
    day.item()
    day.at(0)
    assert day.at(50) == 0                                             # the server was off for a while


def test_wake_me_up(day, line, monkeypatch):
    day.item(call=True, text="uyanma vakti, kimya çalışacaksın")
    assert day.at(0) == 1 and day.rings[0].endswith(" Kimya çalışacaksın.") and "kalkma vakti" in day.rings[0].lower()
    assert [day.at(m) for m in (2, 3.1, 5, 6.3, 10, 20)] == [1, 2, 2, 3, 3, 3]                   # three times, every three minutes
    day.item(call=True)
    day.rings.clear()
    assert day.at(0) == 1
    line.state["read"] = day.start + 90                                                        # he is awake: he has read it
    assert [day.at(m) for m in (3.1, 9)] == [1, 1]
    day.item(call=True)
    day.rings.clear()
    day.answers = [(False, "there is a call already", False), (True, "", True)]
    assert [day.at(m) for m in (0, .3, 9)] == [1, 2, 2]                                          # they were talking: right after that


def test_when_his_phone_does_not_even_ring(day, line):
    """31 Dec: the calling program was being updated when he was to be called; that counted as a try, and he was called minutes late."""
    out = (False, "<urlopen error [Errno 111] Connection refused>", False)
    day.item(call=True)
    day.answers = [out, out, (True, "", True)]
    assert [day.at(m / 60) for m in (0, 10, 16, 32, 60)] == [1, 1, 2, 3, 3] and not line.told
    day.item(call=True)
    day.answers = [out] * 5
    assert [day.at(1 + m / 60) for m in (0, 16, 32)] == [4, 5, 6] and not line.told
    day.at(1 + 48 / 60)
    assert line.told == ["I cannot phone you right now, sir (%s), so here it is: buy milk" % out[1]]
    assert [day.at(1 + m / 60) for m in (64, 80, 120)] == [7, 8, 8] and len(line.told) == 1          # told once; he goes on, but slower
    assert [day.at(m) for m in (3.5, 6.6, 9.7, 20)] == [9, 10, 11, 11] and len(line.told) == 1       # now it rings: three times
    day.item()                                                                                       # one that he has not seen
    day.rings.clear()
    day.answers = [out]
    assert [day.at(m) for m in (21, 24, 25.1, 25.2, 25.4, 28)] == [0, 0, 1, 1, 2, 2]


def test_a_call_he_asked_for_is_not_written_too(day, line, monkeypatch):
    """31 Dec: his phone rang, and the reminder came as a message at the same moment."""
    day.item(call=True)
    day.answers = [(True, "", True)]
    assert [day.at(0), day.at(5)] == [1, 1] and not day.sent and not line.told
    day.item(call=True)
    assert [day.at(m) for m in (6, 9.1, 12.2, 20)] == [2, 3, 4, 4]
    assert not day.sent and line.told == ["I rang you, sir, but you did not answer: buy milk"]        # once, however often it rings
    day.item(call=True, text="süt almayı unutma")
    line.told.clear()
    down = [True]
    monkeypatch.setattr(phone, "_notify", [lambda text: False if down[0] else line.told.append(text)])  # WhatsApp takes nothing
    assert day.at(21) == 5 and not line.told
    down[0] = False
    assert day.at(24.2) == 6 and line.told == ["Aradım ama açmadınız efendim: süt almayı unutma"]
    day.item(call=True)
    line.told.clear()
    down[0] = True
    assert [day.at(m) for m in (30, 33.1, 36.2, 39)] == [7, 8, 9, 9] and not line.told
    down[0] = False
    assert day.at(40) == 9 and len(line.told) == 1 and day.at(41) == 9 and len(line.told) == 1        # told in the end


# ---------------------------------------------------------------- one mind: what happened on the phone is known everywhere
@pytest.fixture
def calls(line, monkeypatch):
    storage.save(phone.CALLS, [])
    noted = []
    monkeypatch.setattr(brain, "note", lambda *a: noted.append(a))
    yield noted
    storage.save(phone.CALLS, [])


def test_a_call_that_carried_only_one_voice(line, monkeypatch):
    """1 Jan: he said goodbye into a line that brought nothing of his. The calling program rings again; he knows it everywhere."""
    storage.save(phone.CALLS, [])
    line.answer = (True, "", True)
    phone._write({"t": time.time(), "by": "jarvis", "why": "his reminder: test", "say": "Test.", "answered": True})
    phone._route_called({"event": "over", "by": "jarvis", "seconds": 14, "deaf": True})
    assert "answered, 14 seconds; you could not hear him, the line carried only your voice, so you rang again" in phone.NOW()
    phone._route_called({"event": "over", "by": "jarvis", "seconds": 40, "deaf": False})
    assert "answered, 14 seconds; you" in phone.NOW()


def test_the_laptop_hears_that_he_is_on_the_phone(line):
    """1 Jan: "yes, Jarvis" into the phone woke the Jarvis on the laptop beside him."""
    line.state["calling"] = True
    assert phone.STATUS["on_call"]() is True
    line.state["calling"] = False
    assert phone.STATUS["on_call"]() is False


def _over(by, seconds):
    return phone._route_called({"event": "over", "by": by, "seconds": seconds})


def test_he_knows_that_he_has_phoned(calls, line, monkeypatch):
    assert phone.NOW() == ""
    assert phone.ring("Good evening, sir.", "he had asked you to") == (True, "", True)
    assert calls == [("(You phoned me: he had asked you to.)", "Good evening, sir.", "call")]
    _over("jarvis", 154)
    line.answer = {"answered": False, "rang": True, "why": "he did not answer"}
    phone.ring("Milk.", "his reminder: buy milk")
    line.answer = {"answered": False, "rang": False, "why": "there is a call already"}
    phone.ring("Milk.", "his reminder: buy milk")                                                   # that is no call
    assert len(calls) == 1
    said = phone.NOW()
    assert re.fullmatch(r"YOUR PHONE CALLS WITH HIM, the last first: \d\d:\d\d you phoned him \(his reminder: buy milk\), "
                        r"he did not answer; \d\d:\d\d you phoned him \(he had asked you to\), he answered, 3 min\.", said), said
    seen = []
    monkeypatch.setattr(llm, "run", lambda contents, **k: seen.append(k["system"]) or llm.Result("I did, sir.", [], "m"))
    for via in (None, "pc", "pc-voice", "wa-voice", "call"):
        brain.ask("did you try to reach somebody", store=False, via=via)
    assert len(seen) == 5 and all(said in s for s in seen)
    rows = storage.load(phone.CALLS, [])
    for r in rows:
        r["t"] -= 90000
    storage.save(phone.CALLS, rows)
    assert phone.NOW() == ""                                                                       # two days later it is no news


def test_he_calls_back(calls, line):
    assert phone._route_called({"event": "begun", "by": "him"}) == {"say": "Yes, sir?"}
    assert calls == [("(I phoned you.)", "Yes, sir?", "call")]
    _over("him", 40)
    assert "he phoned you, 40 seconds" in phone.NOW()
    line.answer = {"answered": False, "rang": True, "why": "he did not answer"}
    phone.ring("Sir, you have not seen my message: buy milk.", "his reminder: buy milk")
    assert phone._route_called({"event": "begun", "by": "him"}) == {"say": "Sir, you have not seen my message: buy milk."}
    _over("him", 10)
    assert phone._route_called({"event": "begun", "by": "him"}) == {"say": "Yes, sir?"}              # told once
    line.answer = {"answered": True}
    phone.ring("Good evening, sir.", "he had asked you to")
    assert phone._route_called({"event": "begun", "by": "him"}) == {"say": "Yes, sir?"}              # that one he had answered
    line.answer = {"answered": False, "rang": True, "why": "he did not answer"}
    phone.ring("Old.", "old")
    rows = storage.load(phone.CALLS, [])
    rows[-1]["t"] -= 4 * 3600
    storage.save(phone.CALLS, rows)
    assert phone._route_called({"event": "begun", "by": "him"}) == {"say": "Yes, sir?"}


def test_he_asks_to_be_called(monkeypatch):
    storage.save(reminders.REM, [])
    when = (datetime.datetime.now(config.TZ) + datetime.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
    assert "phone will ring" in reminders.set_reminder(when, "get up", True) and "ring" not in reminders.set_reminder(when, "buy milk")
    assert [bool(i.get("call")) for i in storage.load(reminders.REM, [])] == [True, False]
    assert "get up (by phone)" in reminders.list_reminders() and "milk (by" not in reminders.list_reminders()
    storage.save(reminders.REM, [])
    for said, wrong in (("I will call you at seven, sir.", True), ("Sizi yedide arayacağım efendim.", True),
                        ("I called you at noon, sir.", False), ("Your mother will call you.", False)):
        assert bool(brain._violation("call me at seven", said, [])) is wrong, said
        assert not brain._violation("call me at seven", said, ["set_reminder"])
