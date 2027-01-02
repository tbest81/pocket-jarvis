"""A second transcriber (ElevenLabs Scribe): what is sent, when it is used, and that Gemini takes over when it fails."""
import base64
import io
import json
import os
import sys
import urllib.error

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis import brain, config, llm, registry, spoken, storage  # noqa: E402
from jarvis.skills import scribe, voice  # noqa: E402

SOUND = base64.b64encode(b"RIFFsound").decode()


@pytest.fixture
def eleven(monkeypatch, tmp_path):
    """ElevenLabs says what is in .says; .asked holds the requests."""
    monkeypatch.setattr(scribe, "KEY", str(tmp_path / "k"))
    (tmp_path / "k").write_text("secret-key\n")
    storage.write_text(scribe.CHOICE, "")

    class Net:
        says, asked = "hello", []

        def __call__(self, req, timeout):
            self.asked.append((req, timeout))
            if isinstance(self.says, Exception):
                raise self.says
            return io.BytesIO(json.dumps({"text": self.says, "language_code": "eng"}).encode())
    net = Net()
    net.asked = []
    monkeypatch.setattr(scribe.urllib.request, "urlopen", net)
    monkeypatch.setattr(voice, "by_gemini", lambda audio, mime, wake: "gemini heard")
    yield net
    storage.write_text(scribe.CHOICE, "")


def test_nothing_changes_until_it_is_chosen(eleven):
    assert voice._route_transcribe({"audio_b64": SOUND, "mime": "audio/wav"}) == {"text": "gemini heard"} and not eleven.asked
    assert scribe._route_use({"engine": "whisper"})["error"] and scribe.chosen() == "gemini"
    assert scribe._route_use({"engine": "scribe"}) == {"engine": "scribe"}
    assert voice._route_transcribe({"audio_b64": SOUND, "mime": "audio/wav"}) == {"text": "hello"} and len(eleven.asked) == 1


def test_what_is_sent(eleven, monkeypatch):
    monkeypatch.setattr(spoken, "_known", lambda: ["HOME-USDT", "ARC-USDT", "HOME-USDT"])
    scribe.listen(b"RIFFsound", "audio/ogg")
    req, timeout = eleven.asked[0]
    body = req.data.decode("latin-1")
    assert req.get_header("Xi-api-key") == "secret-key" and timeout == scribe.WAIT and req.full_url == scribe.URL
    edge = req.get_header("Content-type").split("boundary=")[1]
    assert body.count("--" + edge) == body.count("Content-Disposition") + 1 and body.endswith("--%s--\r\n" % edge)
    for name, value in (("model_id", "scribe_v3"), ("language_code", "eng"), ("secondary_language_codes", "tur"), ("keyterms", "HOME"),
                        ("keyterms", "trade durum"), ("tag_audio_events", "false")):
        assert 'name="%s"\r\n\r\n%s\r\n' % (name, value) in body, name
    assert body.count("\r\nHOME\r\n") == 1 and 'filename="a.ogg"\r\nContent-Type: audio/ogg\r\n\r\nRIFFsound\r\n' in body


def test_no_name_sounds_like_his_call():
    """30 Dec: with the artist "Heijan" among the names "hey jarvis" was written down as "Heijan versiyonu", and he was not heard."""
    assert not [n for n in scribe.ARTISTS if n.lower().startswith(("hey", "hei", "ey", "jar", "car"))]


def test_the_names_he_says_are_known(eleven, monkeypatch):
    """30 Dec: "Search for Mertcan Bahar" was written down as "Mercan Bahar"."""
    storage.write_text(scribe.NAMES, "")
    monkeypatch.setattr(spoken, "_known", lambda: ["HOME-USDT"] * 3)
    say = lambda text: next(h(text, m) for rx, h in scribe.COMMANDS if (m := rx.search(text)))                          # noqa: E731
    assert {"Mertcan Bahar", "HOME", "Alfa", "Beta"} <= set(scribe._names()) and "Henüz" in say("isimler")
    assert "“Dante Alighieri”" in say("isim ekle  dante   alighieri").replace("dante alighieri", "Dante Alighieri")
    say("isim ekle Dante Alighieri")
    say("add name: Lvbel <C5>")
    assert scribe._added() == ["Dante Alighieri", "Lvbel C5"] and say("isimler") == "Öğrettiğiniz isimler: Dante Alighieri, Lvbel C5."
    assert scribe._names().index("Dante Alighieri") < scribe._names().index("Ezhel") and scribe._names().count("Lvbel C5") == 1
    assert "en fazla" in say("isim ekle a b c d e f") and len(scribe._added()) == 2
    for i in range(120):
        say("isim ekle Name%d" % i)
    assert len(scribe._names()) <= scribe.MOST and "Name119" in scribe._names() and "Name3" not in scribe._names()
    assert all(len(n) <= 50 and len(n.split()) <= 5 for n in scribe._names())
    monkeypatch.setattr(scribe, "ARTISTS", ["Artist%d" % i for i in range(200)])
    assert len(scribe._names()) == scribe.MOST < 100                       # from 100 names on every sentence costs more
    storage.write_text(scribe.NAMES, "")


@pytest.mark.parametrize("fault", [
    urllib.error.HTTPError(scribe.URL, 401, "no", {}, io.BytesIO(b'{"detail": {"status": "missing_permissions"}}')), TimeoutError("slow")])
def test_gemini_takes_over_when_it_fails(eleven, fault):
    scribe._route_use({"engine": "scribe"})
    eleven.says = fault
    assert voice._route_transcribe({"audio_b64": SOUND}) == {"text": "gemini heard"}


@pytest.mark.parametrize("says, wake, answer", [
    ("Hey Jarvis, what are my trades?", True, {"called": True, "text": "Jarvis, what are my trades?"}),
    ("I am going to bed now.", True, {"called": False, "text": "", "heard": "I am going to bed now."}),
    ("", True, {"called": False, "text": "", "heard": ""}), ("", False, {"text": ""}), ("(music)", False, {"text": ""})])
def test_the_name_is_looked_for_in_its_words_too(eleven, says, wake, answer):
    scribe._route_use({"engine": "scribe"})
    eleven.says = says
    assert voice._route_transcribe({"audio_b64": SOUND, "wake": wake}) == answer


def test_both_are_tried_on_the_same_recording(eleven):
    eleven.says = "our HOME short"
    got = scribe._route_try({"audio_b64": SOUND, "mime": "audio/wav"})
    assert got["gemini"]["text"] == "gemini heard" and got["scribe"]["text"] == "our HOME short" and got["scribe"]["secs"] >= 0
    eleven.says = urllib.error.HTTPError(scribe.URL, 401, "no", {}, io.BytesIO(b"missing_permissions"))
    assert "401" in scribe._route_try({"audio_b64": SOUND})["scribe"]["error"]
    registry.load()
    assert {"POST /stt_try", "POST /stt_use"} <= set(registry.ROUTES)


@pytest.mark.parametrize("heard, twice", [
    ("treat the room", True), ("Hey Jarvis, treat gear doge", True), ("işlem durum", True), ("close my HOME trade", True),
    ("Our HOME short went up a little again today, I guess.", False), ("Okay, what are my trades?", False),
    ("işlemlerim nasıl", False), ("take it easy", False)])
def test_only_what_may_be_a_command_is_listened_to_twice(monkeypatch, heard, twice):
    """30 Dec: "our HOME short is going well" was written down as "ARC HOME short", because ARC was among the names it was given."""
    monkeypatch.setattr(spoken, "_known", lambda: ["HOME-USDT", "ARC-USDT", "DOGE-USDT"])
    assert spoken.mentions_trades(heard) is twice


@pytest.mark.parametrize("heard, again, text", [
    ("our HOME short", "ARC HOME short", "our HOME short"), ("close dodge trade", "close DOGE trade", "close DOGE trade"),
    ("close HOME ark", "close HOME", "close HOME"), ("close home", "close HOME", "close HOME")])
def test_the_second_listening_cannot_put_a_coin_beside_the_one_he_named(monkeypatch, heard, again, text):
    monkeypatch.setattr(spoken, "_known", lambda: ["HOME-USDT", "ARC-USDT", "DOGE-USDT"])
    left = [heard, again]
    monkeypatch.setattr(voice, "_written", lambda part, asked, seconds: left.pop(0))
    assert voice.by_gemini(b"RIFFsound", "audio/wav", False) == text and not left


def test_gemini_is_not_told_the_name_and_silence_has_a_word(monkeypatch):
    """30 Dec: told the name, it wrote "Jarvis, open Wikipedia." for three seconds of silence."""
    asked, says = [], ["Carvis, what's up?", "<none>"]
    monkeypatch.setattr(voice, "_written", lambda part, prompt, seconds: asked.append(prompt) or says.pop(0))
    assert voice._route_transcribe({"audio_b64": SOUND}) == {"text": "Jarvis, what's up?"}
    assert voice._route_transcribe({"audio_b64": SOUND}) == {"text": ""}
    assert not any("jarvis" in p.lower() for p in asked) and "<none>" in asked[0]


def test_asked_aloud_the_fast_models_join_after_the_first_strong_one(monkeypatch):
    """30 Dec: "What's your opinion?" was answered after ten seconds, two strong models were waited for one after the other."""
    chains = []
    monkeypatch.setattr(llm, "run", lambda contents, models, **k: chains.append(models) or llm.Result("Fine, sir.", [], models[0]))
    monkeypatch.setattr(brain, "_strong_rest_until", [0])
    fast = config.FAST_MODELS[0]
    for via in ("pc-voice", None):
        brain.answer("what's your opinion on these shoes, should I take them?", via=via)
    monkeypatch.setattr(llm, "run", lambda contents, models, **k: llm.Result("Fine, sir.", [], fast))
    brain.answer("what's your opinion on these shoes, should I take them?", via="pc-voice")
    assert brain._strong_rest_until == [0]                    # one of them was slow, not all: on WhatsApp they are asked as before
    brain.answer("what's your opinion on these shoes, should I take them?")
    assert brain._strong_rest_until[0] > 0
    assert chains[0][:2] == [config.STRONG_MODELS[0], fast] and chains[1][:3] == [*config.STRONG_MODELS[:2], fast]
    assert sorted(chains[0]) == sorted(chains[1])
    del chains[:]
    monkeypatch.setattr(brain, "_strong_rest_until", [0])
    monkeypatch.setattr(llm, "run", lambda contents, models, **k: chains.append(models) or llm.Result("Fine, sir.", [], models[0]))
    brain.answer("what's your opinion on the market, should I buy?", via="pc-voice")
    assert chains[0][:3] == [*config.STRONG_MODELS[:2], fast]                   # there he wants them to be waited for, aloud as well
