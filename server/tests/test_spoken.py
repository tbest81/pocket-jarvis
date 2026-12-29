"""29 Dec: "it may also work when I say it, but it should ask whether that is what I wanted". What touches money or the
settings is never done on a spoken sentence alone: Jarvis says back what he understood and waits for a plain yes."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis import brain, llm, registry, spoken, storage  # noqa: E402
from jarvis.skills import autotrade as at  # noqa: E402
from jarvis.skills import bingx, copytrade, voice  # noqa: E402
from test_autotrade import check, ex, word  # noqa: E402,F401


@pytest.fixture
def mic(word, monkeypatch):  # noqa: F811
    spoken._asked.clear()
    word.now = [at.time.time()]
    monkeypatch.setattr(spoken, "time", type("T", (), {"time": staticmethod(lambda: word.now[0])}))
    word.say = lambda text, via="pc-voice": brain.ask(text, store=False, via=via)
    yield word
    spoken._asked.clear()


def asks(reply):
    return reply.startswith("Just to be sure, sir: you want me to ") and reply.endswith(" Yes or no?")


@pytest.mark.parametrize("said", [
    "trade gir DOGE", "Trade gir Doge.", "trade gear doge", "Trade girl, Doge.", "trade gir", "Enter the DOGE trade.",
    "open the doge trade",
    "Can you open the trade?", "please take the dogecoin position", "DOGE'a gir", "okay, enter the trade now", "I want to open doge"])
def test_an_entry_said_aloud_is_asked_first(mic, said):
    mic.post()
    reply = mic.say(said)
    assert asks(reply) and "open Beta's DOGE long with real money" in reply and not mic.entries()
    assert "👍 Beta: DOGE LONG" in mic.say("Yes, sir.") and len(mic.entries()) == 1
    mic.say("yes")
    assert len(mic.entries()) == 1                                             # the yes counts once


@pytest.mark.parametrize("said", ["trade kapat DOGE", "Trade kapat, Doge.", "close DOGE",
                                  "Close the Doge trade please",
                                  "get me out of doge", "DOGE'u kapat", "trade cap it doge",
                                  "close it", "can you close my position?", "exit dogecoin"])
def test_a_close_said_aloud_is_asked_first(mic, monkeypatch, said):
    mic.post()
    mic.tell("trade gir DOGE")
    monkeypatch.setitem(bingx._last, "positions", (mic.now[0], [
        {"symbol": "DOGE-USDT", "positionAmt": "248", "positionSide": "BOTH", "unrealizedProfit": "-1.25"}]))
    reply = mic.say(said)
    assert asks(reply) and "close DOGE long, now about -1.25 dollars" in reply and mic.pos[("DOGE-USDT", "long")]
    assert "Kapatıyorum: DOGE LONG" in mic.say("evet") and not mic.pos[("DOGE-USDT", "long")]


def test_closing_everything_says_that_it_is_everything(mic):
    storage.save(at.STATE, dict(at._load(), held={"DOGE-USDT|long": {"entries": 1}, "INJ-USDT|short": {"entries": 1}}))
    for said in ("trade kapat", "close all my trades", "hepsini kapat"):
        reply = mic.say(said)
        assert asks(reply) and "close ALL 2 trades I opened: DOGE long; INJ short" in reply, said
        assert mic.say("no") == "Alright, I did nothing, sir." and not at._load()["closing"]
    assert not asks(mic.say("close it"))                                       # which one?
    assert "close INJ short" in mic.say("close inj")


@pytest.mark.parametrize("answer", ["No.", "no, not that one", "hayır", "iptal", "vazgeçtim", "Play some music.", "yes but the other one",
                                    "what is the price of bitcoin", "yesterday"])
def test_anything_but_a_plain_yes_does_nothing(mic, answer):
    mic.post()
    assert asks(mic.say("trade gir doge"))
    mic.say(answer)
    mic.say("yes")                                                             # and a later yes belongs to something else
    assert not mic.entries()


def test_a_yes_that_comes_too_late_does_nothing(mic):
    mic.post()
    mic.say("trade gir doge")
    mic.now[0] += spoken.WAIT + 1
    assert "more than 2 minutes ago, so I did nothing" in mic.say("yes") and not mic.entries()


def test_the_question_is_answered_where_it_was_asked(mic):
    mic.post()
    mic.say("trade gir doge")
    mic.say("yes", via="wa-voice")
    mic.tell("evet")
    assert not mic.entries()
    mic.say("yes", via="pc")                                                   # typed on the laptop: the same place
    assert len(mic.entries()) == 1


def test_a_voice_note_is_asked_too_and_a_typed_yes_answers_it(mic):
    mic.post()
    assert asks(mic.say("trade gir doge", via="wa-voice")) and not mic.entries()
    mic.tell("evet")
    assert len(mic.entries()) == 1


@pytest.mark.parametrize("via", [None, "pc"])
def test_a_typed_command_goes_through_at_once(mic, via):
    mic.post()
    assert "👍" in mic.say("trade gir DOGE", via=via) and len(mic.entries()) == 1


@pytest.mark.parametrize("said, what", [
    ("trade dur", "stop opening new trades"), ("trade stop", "stop opening new trades"), ("trade deneme", "go to the test mode"),
    ("trade canlı", "with real money from now on"), ("trade liq 5", "change a setting of the copying: trade liq 5"),
    ("trade pay 5", "change a setting"), ("trade birebir", "change a setting"), ("trade takip ikisi", "change a setting"),
    ("trade kasa alfa 2m", "change a setting"), ("trade kontrol", "open and close one small real trade")])
def test_settings_are_asked_too(mic, monkeypatch, said, what):
    monkeypatch.setattr(copytrade, "_check_run", lambda *a: None)
    before = storage.load(at.STATE, {}), storage.load(copytrade.STATE, {})
    reply = mic.say(said)
    assert asks(reply) and what in reply
    assert (storage.load(at.STATE, {}), storage.load(copytrade.STATE, {})) == before


def test_every_command_that_changes_something_is_asked(mic):
    """A command added later must be put on one of the two sides, not forgotten."""
    quiet = {"_cmd_diary", "_cmd_photo", "_cmd_post", "_cmd_text", "_cmd_status", "_cmd_help", "_cmd_go", "_cmd_close_words",
             "_cmd_unclear"}
    asked = {"_cmd_check", "_cmd_enter", "_cmd_liq", "_cmd_exact", "_cmd_share", "_cmd_bank", "_cmd_follow", "_cmd_mode", "_cmd_close",
             "_cmd_forget"}
    assert {h.__name__ for _, h in copytrade.COMMANDS + at.COMMANDS} == quiet | asked


@pytest.mark.parametrize("said", [
    "trade durum", "trade yardım", "how is my DOGE trade?", "why did you not open the doge trade", "take me home", "close your eyes",
    "Close the document.", "open youtube", "we enter the night", "I took the doge for a walk", "trade update on doge",
    "should I close DOGE?", "what happens when I close doge?"])
def test_ordinary_sentences_are_not_taken_for_orders(mic, said):
    mic.post()
    mic.post("INJ long", symbol="INJ", entry="20", stop="18", target="25")
    reply = mic.say(said)
    assert reply == "Fine, sir." or said in ("trade durum", "trade yardım", "Close the document.")
    assert not spoken._asked and not mic.entries()


def test_a_question_about_closing_is_a_question(mic):
    mic.post()
    mic.tell("trade gir DOGE")
    assert "şunu yaz" in mic.say("Close DOGE now, or wait for the target?") and not spoken._asked
    assert mic.pos[("DOGE-USDT", "long")]


def test_a_yes_to_something_else_reaches_the_model(mic):
    """"Shall I shut down your PC?" is asked by the model; its yes is none of this file's business."""
    for via in ("pc-voice", "wa-voice", "pc", None):
        assert mic.say("yes", via=via) == "Fine, sir."


@pytest.mark.parametrize("via, told", [("pc", True), ("pc-voice", True), ("wa-voice", False), (None, False)])
def test_the_model_knows_when_he_is_at_the_laptop(mic, monkeypatch, via, told):
    seen = []
    monkeypatch.setattr(llm, "run", lambda contents, **k: seen.append(contents) or llm.Result("Fine, sir.", [], "m"))
    mic.say("how are you", via=via)
    note = {"pc": brain.TYPED_NOTE, "pc-voice": brain.PC_NOTE}.get(via, "(Channel:")
    assert any(note in (p.text or "") for p in seen[0][-1].parts) == told


def test_when_it_is_not_clear_which_trade_nothing_is_asked_or_opened(mic):
    mic.post()
    mic.post("INJ long", symbol="INJ", entry="20", stop="18", target="25")
    assert "Hangisi?" in mic.say("trade gir") and not spoken._asked
    assert not asks(mic.say("open the trade")) and asks(mic.say("open the inj trade"))
    assert "yok" in mic.say("trade gir BTC") and "pozisyon yok" in mic.say("trade kapat")
    at._set("off")
    assert "kapalı" in mic.say("trade gir doge") and "kapalı" in mic.say("open the doge trade") and not spoken._asked
    assert not mic.entries()


def test_a_coin_closed_to_bots_is_answered_not_asked(mic, monkeypatch):
    monkeypatch.setattr(at, "blocked", lambda sym: True)
    mic.post()
    assert "🔒" in mic.say("open the doge trade") and not spoken._asked and not mic.entries()


def test_names_of_coins():
    assert spoken._coins("close bitcoin", ["BTC-USDT", "ETH-USDT"]) == ["BTC"]
    assert spoken._coins("HOME'u kapat", ["HOME-USDT"]) == ["HOME"]
    assert spoken._coins("homes and arc", ["HOME-USDT", "ARC-USDT"]) == ["ARC"]        # the exact name before the near one
    assert spoken._coins("take a trade, I said", ["A-USDT", "I-USDT", "H-USDT"]) == []
    assert spoken._coins("open the H trade", ["H-USDT"]) == ["H"] and spoken._coins("open h", ["H-USDT"]) == []


def test_the_transcriber_is_told_the_commands_and_the_coins(mic, monkeypatch):
    mic.post()
    seen = _hears(monkeypatch, "treat the room", "trade durum")
    assert voice._route_transcribe({"audio_b64": "AAAA"}) == {"text": "trade durum"}
    assert "'trade gir COIN'" in seen[1] and "Coins he may name now: DOGE." in seen[1] and "really what he said" in seen[1]
    monkeypatch.setattr(at, "held", lambda: 1 / 0)
    assert "trade durum" in spoken.hint()


def _hears(monkeypatch, *answers):
    """The transcriber answers these one after the other; returns the prompts it got."""
    prompts, left = [], list(answers)

    def call(parts, **k):
        prompts.append(parts[1])
        a = left.pop(0)
        if isinstance(a, Exception):
            raise a
        return type("R", (), {"text": a, "candidates": []})
    monkeypatch.setattr(llm, "call", call)
    return prompts


@pytest.mark.parametrize("heard", ["", "What time is it?", "open Spotify", "müziği kapat", "take a straight road", "thank you"])
def test_the_commands_are_not_put_into_the_transcribers_mouth(mic, monkeypatch, heard):
    """29 Dec 15:53: he said something short, the prompt was full of trade commands, and "trade durum" was written down."""
    mic.post()
    seen = _hears(monkeypatch, heard)
    assert voice._route_transcribe({"audio_b64": "AAAA"}) == {"text": heard}
    assert len(seen) == 1 and "trade" not in seen[0].lower() and "DOGE" not in seen[0]


@pytest.mark.parametrize("heard, again, wake, text", [
    ("close doge", "close DOGE", False, "close DOGE"),                                        # one of his coins is named
    ("tred durum", "", False, "tred durum"), ("trades", RuntimeError("busy"), False, "trades"),      # nothing better: the first stays
    ("Hey Jarvis, treat gear doge", "Hey Jarvis, trade gir DOGE", True, "Jarvis, trade gir DOGE"),
    ("Hey Jarvis, treat gear doge", "trade gir DOGE", True, "Jarvis, treat gear doge")])       # the call must not get lost
def test_a_trade_is_listened_to_twice(mic, monkeypatch, heard, again, wake, text):
    mic.post()
    seen = _hears(monkeypatch, heard, again)
    assert voice._route_transcribe({"audio_b64": "AAAA", "wake": wake})["text"] == text
    assert len(seen) == 2 and "'trade durum'" not in seen[0] and "'trade durum'" in seen[1]


def test_the_question_and_the_yes_are_remembered(mic, monkeypatch):
    kept = []
    monkeypatch.setattr(brain, "_remember", lambda said, reply, via=None: kept.append((said, reply[:20], via)))
    mic.post()
    brain.ask("trade gear doge", via="pc-voice")
    brain.ask("yes", via="pc-voice")
    assert kept[0] == ("trade gear doge", "Just to be sure, sir", "pc-voice") and kept[1][0] == "yes" and "👍 Beta" in kept[1][1]


def test_no_skill_no_trouble(monkeypatch):
    monkeypatch.setattr(registry, "COMMANDS", [])
    monkeypatch.setattr(brain, "answer", lambda *a: "Hello, sir.")
    assert brain.ask("hello there", store=False, via="pc-voice") == "Hello, sir."


def test_an_error_on_the_way_never_lets_a_spoken_order_through(mic, monkeypatch):
    mic.post()
    monkeypatch.setattr(spoken, "_order", lambda text: 1 / 0)
    assert "type it" in mic.say("trade gir doge") and "type it" in mic.say("trade gir doge", via="wa-voice") and not mic.entries()
    monkeypatch.setattr(spoken, "before", lambda text, via: 1 / 0)
    assert "👍" in mic.say("trade gir DOGE", via=None) and len(mic.entries()) == 1           # what he types goes on


def test_one_of_two_trades_in_a_coin_can_be_said(mic):
    storage.save(copytrade.STATE, {"signals": [
        {"trader": "Beta", "symbol": "DOGE-USDT", "side": side, "open": True, "entry": .1, "size": None, "t": at.time.time(), "stop": stop}
        for side, stop in (("long", .08), ("short", .12))]})
    assert "trade gir DOGE long" in mic.say("trade gir doge") and "trade gir DOGE short" in mic.say("enter the doge trade")
    assert asks(mic.say("trade gir doge short")) and "DOGE short" in mic.say("trade gir doge short") and not mic.entries()
    mic.say("yes")
    assert at.held() == {"DOGE-USDT|short"}


def test_calling_off_an_entry_on_its_way_is_asked_too(mic, monkeypatch):
    mic.post()
    monkeypatch.setattr(at, "_spawn", lambda *a: None)
    mic.tell("trade gir doge")
    assert asks(mic.say("close doge")) and "DOGE long" in mic.say("trade kapat doge")
    assert "girmiyorum" in mic.say("yes")
