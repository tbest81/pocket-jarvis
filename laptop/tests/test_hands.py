"""A job in his browser, the laptop's side: every step is done in the browser only, he can end it at any moment, and it does not fight
with him over the mouse."""
import base64
import json
import os
import re
import sys
import time
import types
import urllib.request

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.modules.setdefault("sounddevice", types.ModuleType("sounddevice"))

import browser  # noqa: E402
import common  # noqa: E402
import hands  # noqa: E402
import pc_remote  # noqa: E402
import talk  # noqa: E402
from test_browser import CHAT, ME, SHOP, WEB, Desk  # noqa: E402


@pytest.fixture
def desk(monkeypatch):
    """A desk with a mouse; time passes only when somebody sleeps. .shots: how many pictures were taken."""
    def put(*order):
        d = Desk(*order)
        d.mouse, d.now, d.shots, d.opened, d.on_sleep = [(5, 5)], 1000.0, 0, [], lambda: None
        d.cursor = lambda: d.mouse[0] if len(d.mouse) == 1 else d.mouse.pop(0)
        click = d.click

        def click_there(x, y):
            click(x, y)
            d.mouse = [(x, y)]
        d.click = click_there

        def sleep(s):
            d.now += s
            d.on_sleep()

        def picture(without_me):
            d.shots += 1
            assert without_me
            return b"x" * 1000
        clock = types.SimpleNamespace(time=lambda: d.now, sleep=sleep)
        monkeypatch.setattr(browser, "_desk", lambda: d)
        monkeypatch.setattr(browser, "time", clock)
        monkeypatch.setattr(hands, "time", clock)
        monkeypatch.setattr(browser.webbrowser, "open", d.opened.append)
        monkeypatch.setattr(hands, "_job", {"id": "", "t": 0.0, "stopped": "", "mouse": None, "opened": False})
        d.step = lambda do=None, job="j1", **k: hands.step(dict({"job": job, "do": do or {}}, **k), picture)
        return d
    return put


def test_a_look_is_a_picture_of_the_page_and_moves_jarvis_out_of_the_way(desk):
    d = desk(ME, WEB)
    got = d.step()
    assert base64.b64decode(got["jpg_b64"]) == b"x" * 1000 and got["title"].startswith("Lo-fi beats") and d.did == [("away", ME)]


def test_without_a_browser_in_front_there_is_no_picture(desk):
    """What he has open besides the browser (a chat, a letter) is nobody's business."""
    d = desk(ME, CHAT, WEB)
    assert d.step() == {"title": ""} and not d.shots


@pytest.mark.parametrize("do, did", [
    ({"click": [0.5, 0.2]}, [(WEB, "click", 500, 100)]),
    ({"type": "cats", "at": [0.5, 0.2], "clear": True, "enter": True},
     [(WEB, "click", 500, 100), (WEB, (0x11, 0x41), 1), (WEB, "cats"), (WEB, (0x0D,), 1)]),
    ({"type": "hello", "at": [0.5, 0.2]}, [(WEB, "click", 500, 100), (WEB, "hello")]),          # nothing of his is selected and replaced
    ({"key": "down"}, [(WEB, (0x22,), 1)]), ({"key": "full screen"}, [(WEB, (0x46,), 1)]), ({"wait": True}, [])])
def test_each_step(desk, do, did):
    d = desk(WEB)
    assert d.step(do)["jpg_b64"] and d.did == did


@pytest.mark.parametrize("do", [{"click": [0.5, 0.2]}, {"type": "x", "at": [0.1, 0.1]}, {"key": "down"}, {}])
def test_where_money_moves_nothing_is_done_and_no_picture_is_taken(desk, do):
    d = desk(SHOP, WEB)
    assert d.step(do) == {"error": "money"} and not d.did and not d.shots


def test_a_page_that_turns_into_a_checkout(desk):
    d = desk(WEB)
    d.on_sleep = lambda: d.titles.__setitem__(WEB, ("brave.exe", "Checkout - Shop"))
    assert d.step({"click": [0.5, 0.2]}) == {"error": "money"} and not d.shots


@pytest.mark.parametrize("do", [{"click": [0.5, 0.2]}, {"type": "x", "at": [0.1, 0.1]}, {"key": "down"}])
def test_other_programs_are_not_touched(desk, do):
    d = desk(CHAT, WEB)
    assert "browser" in d.step(do)["error"] and not d.did


def test_a_point_that_lies_in_another_window(desk):
    d = desk(WEB, CHAT)
    d.at = lambda x, y: CHAT
    assert d.step({"click": [0.9, 0.9]}) == {"error": "that point is not in the browser"} and not d.did


def test_the_first_page_gets_its_own_tab_and_the_next_ones_the_same(desk):
    d = desk(WEB)
    d.step({"open": "https://www.youtube.com"})
    assert d.opened == ["https://www.youtube.com"] and not d.did
    d.step({"open": "https://www.google.com/search?q=x"})
    assert len(d.opened) == 1 and d.did == [(WEB, (0x11, 0x4C), 1), (WEB, "https://www.google.com/search?q=x"), (WEB, (0x0D,), 1)]


def test_the_newest_video_is_asked_from_youtube_itself(desk, monkeypatch):
    d = desk(ME, WEB)
    found = {"title": "New one", "url": "https://www.youtube.com/watch?v=n", "channel": "UZI", "day": "2026-12-26"}
    monkeypatch.setattr(hands.youtube, "newest", lambda name: found if name == "Uzi" else None)
    got = d.step({"newest": "Uzi"})
    assert d.opened == [found["url"]] and got["told"] == "opened the newest video of the channel UZI: “New one”, of 2026-12-26"
    assert got["jpg_b64"] and d.step({"newest": "nobody"}) == {"error": "no channel of that name was found"} and len(d.opened) == 1


def test_a_silent_youtube_does_not_give_the_key_away(desk, monkeypatch, capsys):
    d = desk(WEB)

    def fails(name):
        raise OSError("https://www.googleapis.com/?key=SECRET")
    monkeypatch.setattr(hands.youtube, "newest", fails)
    assert d.step({"newest": "Uzi"}) == {"error": "YouTube did not answer"} and "SECRET" not in capsys.readouterr().out


def test_a_browser_that_was_closed_is_waited_for(desk):
    d = desk(CHAT)
    d.on_sleep = lambda: d.now > 1003 and WEB not in d.order and d.order.insert(0, WEB)
    assert d.step({"open": "https://example.org"})["jpg_b64"]
    d = desk(CHAT)
    assert d.step({"open": "https://example.org"}) == {"error": "the browser did not come to the front"}


@pytest.mark.parametrize("url, why", [
    ("https://bingx.com/x", "money"), ("https://www.paypal.com", "money"), ("file:///c:/x.exe", "that is no address"),
    ("calc.exe", "that is no address"), ("https://my.bank.example.org", "money")])
def test_addresses_that_are_not_opened(desk, url, why):
    d = desk(WEB)
    assert d.step({"open": url}) == {"error": why} and not d.opened


def test_a_window_that_came_in_between_is_not_the_end(desk, capsys):
    """30 Dec: he had clicked somewhere else; no picture was taken, and the job went on blind."""
    d = desk(WEB, CHAT)
    d.on_sleep = lambda: d.now > 1000.5 and d.on_sleep and (d.show(CHAT), setattr(d, "on_sleep", lambda: None))
    got = d.step({"click": [0.5, 0.2]}, log=["model: {}"])
    assert got["jpg_b64"] and d.front() == WEB and "job:   | model: {}" in capsys.readouterr().out


def test_stop_ends_it_at_once(desk):
    d = desk(WEB)
    assert hands.command("stop") is None                       # no job: it is the music he means
    d.step()
    assert hands.command("what is the time") is None and hands.command("stop the music") is None
    assert hands.command("Stop!") == "Stopped, sir." and d.step({"click": [0.5, 0.2]}) == {"error": "stopped"} and not d.did
    assert hands.command("stop") is None and d.step({"click": [0.5, 0.2]}, job="j2")["jpg_b64"]
    assert hands.command("dur artık") == "Stopped, sir."


def test_stop_said_during_a_step(desk):
    d = desk(WEB)
    d.on_sleep = lambda: hands.command("stop")
    assert d.step({"click": [0.5, 0.2]}) == {"error": "stopped"} and not d.shots


def test_a_job_that_is_over_or_forgotten_does_not_take_the_stop_of_the_music(desk):
    d = desk(WEB)
    d.step()
    assert d.step(end=True) == {} and hands.command("stop") is None
    d.step(job="j2")
    d.now += hands.ALIVE + 1
    assert hands.command("stop") is None


def test_his_hand_on_the_mouse(desk):
    """He moved it since the last step: what the picture showed may be gone, so the server looks again. He goes on moving it: over."""
    d = desk(WEB)
    d.step()
    d.mouse = [(9, 9)]
    got = d.step({"click": [0.5, 0.2]})
    assert "look again" in got["failed"] and got["jpg_b64"] and not d.did
    assert "failed" not in d.step({"click": [0.5, 0.2]}) and len(d.did) == 1
    d.mouse = [(i, i) for i in range(100)]
    assert d.step({"click": [0.5, 0.2]}) == {"error": "his hands"} and len(d.did) == 1


def test_it_waits_until_the_page_stands_still(desk):
    d = desk(WEB)
    sizes = [1000, 2000, 3000, 3001]
    got = hands.step({"job": "j", "do": {"click": [0.5, 0.2]}}, lambda without_me: b"x" * sizes.pop(0))
    assert len(base64.b64decode(got["jpg_b64"])) == 3001 and not sizes
    frames = iter(range(1000, 100000, 500))
    began = d.now
    hands.step({"job": "j", "do": {"click": [0.5, 0.2]}}, lambda without_me: b"x" * next(frames))     # a film never stands still
    assert d.now - began < 6


def test_a_new_page_gets_time_to_show_something(desk):
    """30 Dec: the picture of a page that was still loading was sent, and the next click went to its tab."""
    def wait(changes):
        d = desk(WEB)
        d.on_sleep = lambda: changes and d.titles.__setitem__(WEB, ("brave.exe", "A new page - Brave"))
        began = d.now
        d.step({"click": [0.5, 0.2]})
        return d.now - began
    least, change, after, _ = hands.CALM["click"]
    assert wait(True) >= least + after and least + change <= wait(False) < least + change + 0.7


SEVERAL = """click the second video and make it full screen|go to YouTube, look for Uzi and like the first video
open the first one then scroll down|youtube'a gir, mertcan bahar ara, ikinci videoyu aç|youtube'a girip mertcan bahar arat
play Uzi's newest video and like it|play lofi on youtube and turn the comments off
open youtube, search for lofi and open the second one|Amazon'da usb kablo ara ve en ucuzunu aç
can you go to wikipedia and search for Alan Turing"""
ONE = """open youtube and play lofi beats|open spotify and play Get Lucky|play Search and Destroy|play some music|sesi 40 yap|wake up
open the video about cats and dogs|volume 40|go to youtube and search for cats|open discord|play Wait and Bleed|close this tab
write Uzi in the search bar|type dogs in the search box and search|arama kutusuna uzi yaz ve ara|müziği durdur|anarchy çal
uzi'nin arabadan şarkısını aç|go to YouTube and find the newest video of Uzi and play it in full screen"""


def test_what_has_several_steps_is_left_to_the_server(monkeypatch):
    lc = types.SimpleNamespace(handle=lambda text: "here")
    several, one = (re.split(r"[|\n]", x) for x in (SEVERAL, ONE))
    assert [t for t in several if hands.here(lc, t)] == [] and [t for t in one if hands.here(lc, t) != "here"] == []
    assert hands.here(None, "volume 40") is None


def test_what_he_is_told_is_said_by_the_voice_loop(monkeypatch):
    shown, said = [], []
    monkeypatch.setattr(talk, "recent", shown.append)
    monkeypatch.setattr(talk, "bubble", shown.append)
    monkeypatch.setattr(talk, "TO_SAY", [])
    monkeypatch.setattr(talk, "STATE", dict(common.STATE, listening=True))
    talk.tell("Done, sir.", False, False)
    assert shown == ["Jarvis: Done, sir.", "Done, sir."] and not talk.TO_SAY
    talk.tell("Shall I really click “Send”, sir?", True, True)
    talk.speak_up(said.append, 5)
    assert said == ["Shall I really click “Send”, sir?"] and not talk.TO_SAY and talk.STATE["asked"] is True and talk.STATE["follow"]
    assert 8 < talk.STATE["follow_until"] - time.time() <= 10
    for asks, listening in ((False, True), (True, False)):            # after the end of a job he waits to be called
        talk.STATE["listening"] = listening
        talk.tell("Done.", True, asks)
        talk.speak_up(said.append, 5)
        assert not talk.STATE["follow"] and talk.STATE["asked"] is asks


def test_the_server_reaches_both(monkeypatch, desk):
    d = desk(WEB)
    told = []
    monkeypatch.setitem(sys.modules, "talk", types.SimpleNamespace(tell=lambda *a: told.append(a)))
    monkeypatch.setattr(pc_remote, "PORT", 0)
    monkeypatch.setattr(pc_remote, "token", lambda: "t")
    srv = pc_remote.serve(None, lambda without_me: b"jpeg")
    try:
        got = [json.loads(urllib.request.urlopen(urllib.request.Request(
            "http://127.0.0.1:%d%s" % (srv.server_port, path), data=json.dumps(body).encode(), headers={"X-Token": "t"}), timeout=5).read())
            for path, body in (("/step", {"job": "j", "do": {"click": [0.5, 0.2]}}), ("/tell", {"text": "Hi", "aloud": True}))]
    finally:
        srv.shutdown()
        srv.server_close()
    assert got[0]["jpg_b64"] == base64.b64encode(b"jpeg").decode() and d.did and told == [("Hi", True, False)]
