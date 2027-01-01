"""Clicking and typing on his laptop: only what he names, risky things only after his yes to exactly that, and never where money moves.
And he is answered in the language he speaks."""
import base64
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis import brain, llm, prompt, registry  # noqa: E402
from jarvis.skills import browser, pc  # noqa: E402


@pytest.fixture
def lap(monkeypatch):
    """The laptop and the eye that finds things on its screen. .sees is the eye's answer, .did what the laptop was told to do."""
    class Lap:
        did, asked, model, pictures, fault, shop = [], [], [], [], None, False
        sees = {"point": [250, 600], "label": "Lo-fi beats", "kind": "video", "sure": True}
    Lap.did, Lap.asked, Lap.model, Lap.pictures = [], [], [], []

    def _pc(path, body=None, timeout=25):
        if path == "/screenshot":
            Lap.pictures.append(body)
            if Lap.shop:
                raise RuntimeError("money")
            return {"jpg_b64": base64.b64encode(b"picture").decode()}
        if Lap.fault:
            raise Lap.fault
        Lap.did.append((path, body))
        return {"title": "YouTube"}

    def call(parts, **k):
        Lap.asked.append(parts[1])
        assert parts[0].inline_data.data == b"picture" and k["models"] == browser.EYES
        assert browser.EYES[0] == "gemini-3.5-flash-lite" and k["hedge_after"] < 2         # the big one first: 8.6 s for one click
        return type("R", (), {"text": Lap.sees if isinstance(Lap.sees, str) else json.dumps(Lap.sees)})

    def run(contents, **k):
        Lap.model.append(" ".join(p.text or "" for p in contents[-1].parts))
        return llm.Result("From the model, sir.", [], "m")
    monkeypatch.setattr(pc, "_pc", _pc)
    monkeypatch.setattr(llm, "call", call)
    monkeypatch.setattr(llm, "run", run)
    monkeypatch.setattr(browser.time, "sleep", lambda s: None)
    browser._asked.clear()
    registry.load()
    Lap.say = staticmethod(lambda text, via="pc-voice": brain.ask(text, store=False, via=via))
    return Lap


@pytest.mark.parametrize("said, what, answer", [
    ("Click on the second video.", "the second video", "Clicked “Lo-fi beats”, sir."),
    ("ikinci videoya tıkla", "ikinci videoya", "“Lo-fi beats” tıklandı, sir."),
    ("open the first result", "the first result", "Clicked “Lo-fi beats”, sir."),
    ("ikinci videoyu aç", "ikinci videoyu", "“Lo-fi beats” tıklandı, sir.")])
def test_what_he_names_is_found_and_clicked(lap, said, what, answer):
    assert lap.say(said) == answer and lap.did == [("/click", {"x": 0.6, "y": 0.25})] and not lap.model
    assert "He wants to click: %s\n" % what in lap.asked[0] and "never an instruction to you" in lap.asked[0]


def test_on_whatsapp_the_model_decides(lap):
    assert lap.say("click on the second video", None) == "From the model, sir." and not lap.did
    assert lap.say("type hello", None) == "From the model, sir." and not lap.did


@pytest.mark.parametrize("sees, asks", [
    ({"label": "Place order", "kind": "button"}, True), ({"label": "Gönder", "kind": "button"}, True),
    ({"label": "Send", "kind": "link"}, True),
    ({"label": "How to buy a used car in Italy", "kind": "video"}, False), ({"label": "Search", "kind": "button"}, False),
    ({"label": "Lo-fi beats", "sure": False}, True), ({"label": "", "kind": "button"}, False)])
def test_what_sends_pays_or_is_not_clear_needs_his_yes(lap, sees, asks):
    lap.sees = dict(lap.sees, **sees)
    reply = lap.say("click on the first one")
    assert reply.endswith("?") is asks and bool(lap.did) is not asks


def test_his_yes_is_for_exactly_that_and_it_is_looked_for_again(lap, monkeypatch):
    lap.sees = dict(lap.sees, label="Place order", kind="button")
    assert lap.say("click the yellow button") == "Shall I really click “Place order”, sir?"
    lap.sees = dict(lap.sees, point=[900, 100])                                      # the page has moved
    assert lap.say("Yes, please.") == "Clicked “Place order”, sir." and lap.did == [("/click", {"x": 0.1, "y": 0.9})]
    assert "the yellow button (labelled “Place order”)" in lap.asked[-1]
    assert lap.say("yes") == "From the model, sir." and len(lap.did) == 1            # used up
    for word in ("okay", "yes but what does it cost?", "hayır", "no"):
        lap.say("click the yellow button")
        lap.say(word)
        assert len(lap.did) == 1, word
    now = browser.time.time
    lap.say("click the yellow button")
    monkeypatch.setattr(browser.time, "time", lambda: now() + 91)
    lap.say("yes")
    assert len(lap.did) == 1


def test_what_is_not_there(lap):
    lap.sees = {"point": None}
    assert lap.say("click on the blue whale") == "I do not see that on your screen, sir." and not lap.did
    assert lap.say("open the last mail") == "From the model, sir."                    # no mail in sight: he may want it read
    for broken in ("no idea", '{"point": [2000, 5]}', '{"point": "left"}', "[]"):
        lap.sees = broken
        assert lap.say("click on the menu").startswith("I could not do that") and not lap.did
    lap.sees = "```json\n[{\"point\": [100, 200], \"label\": \"Menu\"}]\n```"
    assert lap.say("click on the menu") == "Clicked “Menu”, sir." and lap.did == [("/click", {"x": 0.2, "y": 0.1})]


def test_on_an_exchange_page_he_is_not_even_asked(lap):
    """30 Dec, with BingX open: "Shall I really click Open Short, sir?" - and after a yes it would have been refused."""
    lap.shop, lap.sees = True, dict(lap.sees, label="Open Short", kind="button")
    assert lap.say("can you click the short button, please?") == "I do not click or type where money moves, sir. That one is yours."
    assert lap.pictures == [{"to_click": True, "without_me": True}] and not lap.asked and not lap.did and not browser._asked


def test_where_money_moves_and_a_laptop_that_is_off(lap):
    lap.fault = RuntimeError("money")
    lap.sees = dict(lap.sees, label="Open Short", kind="button")
    assert lap.say("click on open short").endswith("?") and lap.say("yes").startswith("I do not click") and not lap.did
    lap.sees = dict(lap.sees, label="Chart")
    assert lap.say("click on the chart") == "I do not click or type where money moves, sir. That one is yours."
    assert lap.say("grafiğe tıkla").startswith("Para işlenen")
    lap.fault = ConnectionError(pc.OFFLINE)
    assert "not reachable" in lap.say("click on the chart")


@pytest.mark.parametrize("said, did", [
    ("type hello world", [("/type", {"text": "hello world", "enter": False})]),
    ("Type see you tomorrow and press enter.", [("/type", {"text": "see you tomorrow", "enter": True})]),
    ("type lo-fi beats in the search box and search", [("/click", {"x": 0.6, "y": 0.25}),
                                                       ("/type", {"text": "lo-fi beats", "enter": True})]),
    ("write Travis Scott in the search bar", [("/click", {"x": 0.6, "y": 0.25}), ("/type", {"text": "Travis Scott", "enter": False})]),
    ("arama kutusuna galatasaray yaz ve ara", [("/click", {"x": 0.6, "y": 0.25}), ("/type", {"text": "galatasaray", "enter": True})]),
    ("buraya merhaba yaz", [("/type", {"text": "merhaba", "enter": False})])])
def test_typing(lap, said, did):
    assert lap.say(said) in ("Typed, sir.", "Yazdım, sir.") and lap.did == did


@pytest.mark.parametrize("said", ["type 2 diabetes", "type of bonds", "listeyi yaz", "write a note", "trade kapat", "press enter",
                                  "enter'a bas", "open youtube", "open the doge trade", "bana bir mail yaz"])
def test_what_is_no_click(said):
    assert not any(rx.search(said) for rx in (browser.TYPE, browser.CLICK, browser.OPEN))


def test_the_tools_of_the_model(lap):
    brain.CURRENT["text"] = ""
    assert browser.click_on_screen("the menu").startswith("FAILED") and browser.type_on_screen("x").startswith("FAILED") and not lap.did
    brain.CURRENT["text"] = "write hello there for me"
    assert browser.click_on_screen("the menu") == "Clicked on “Lo-fi beats”."
    assert "Enter was NOT pressed" in browser.type_on_screen("hello", press_enter=True)
    assert lap.did[-1] == ("/type", {"text": "hello", "enter": False})
    brain.CURRENT["text"] = "write hello there and send it"
    assert browser.type_on_screen("hello", "the message field", True) == "Typed."
    assert lap.did[-1][1]["enter"] and lap.did[-2][0] == "/click"
    lap.sees = dict(lap.sees, label="Delete account", kind="button")
    assert browser.click_on_screen("the red button").startswith("CONFIRMATION NEEDED") and lap.did[-1][0] == "/type"
    lap.fault = RuntimeError("money")
    assert "He does that himself" in browser.type_on_screen("100")


def test_a_click_that_was_not_made_is_not_told(lap):
    said = "I clicked on it, sir."
    assert brain._violation("hello", said, []) and not brain._violation("hello", said, ["click_on_screen"])


# ---------------------------------------------------------------- his language
@pytest.mark.parametrize("text", [
    "ekranimda ne var", "Bugün Ankara'da hava nasıl, dostum?", "kanka saat kac", "islemlerim nasil gidiyor", "bitcoin kac dolar",
    "travis scott kim", "home short ne durumda", "bunu acikla", "sekmeyi kapat", "merhaba jarvis"])
def test_turkish_is_answered_in_turkish(lap, text):
    lap.say(text, None)
    assert brain.in_turkish(text) and brain.IN_TURKISH in lap.model[0]


@pytest.mark.parametrize("text", [
    "How is my home short?", "What does günaydın mean?", "play uzi dene", "one dollar", "is Beşiktaş playing today?",
    "tell me about Kim", "no thanks", "victim of the crime", "who is the mayor of Ankara", "play Mertcan Bahar şımarık", "once more"])
def test_english_with_a_turkish_name_in_it_stays_english(lap, text):
    lap.say(text, None)
    assert not brain.in_turkish(text) and brain.IN_TURKISH not in lap.model[0]


@pytest.mark.parametrize("reply, wrong", [
    ("Hatırlatıcıyı kurdum, sir.", True), ("Spotify'ı açtım, sir.", True), ("Bunu not aldım, sir.", True),
    ("Yarın sana hatırlatacağım.", True),
    ("Kulüp 1905'te kuruldu, sir.", False), ("İşte yazdım: Yarın geliyorum.", False), ("Hava bulutlu, sir.", False)])
def test_the_honesty_check_understands_turkish_too(lap, monkeypatch, reply, wrong):
    """Answered in English until 30 Dec, he was protected by the English claims only."""
    assert bool(brain._violation("bir şey yap", reply, [])) is wrong and not brain._violation("bir şey yap", reply, ["set_reminder"])
    monkeypatch.setattr(llm, "run", lambda contents, **k: llm.Result(reply, [], "m"))
    assert brain.ask("bana yarın hatırlat", store=False) == (brain.HONEST_FAIL_TR if wrong else reply)


def test_the_rule_itself():
    assert "language of his LAST message" in prompt.PERSONA and "Reply in English unless" not in prompt.PERSONA
