"""Which video is the newest one of the channel he names? YouTube's answers here are small ones of the same shape."""
import os
import re
import sys
import types
import urllib.error

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.modules.setdefault("sounddevice", types.ModuleType("sounddevice"))

import youtube  # noqa: E402

CHANNELS = {"c1": ("Lil Uzi Vert", 9000000), "c2": ("UZI", 3000000), "c3": ("Uzi", 12), "c4": ("Uzi - Topic", 5000000),
            "c5": ("Mert Bahar", 4)}
VIDEOS = {"old": ("Old", "2026-01-01", "PT3M", "none"), "new": ("New", "2026-12-26", "PT2M58S", "none"),
          "short": ("Short", "2026-12-28", "PT31S", "none"), "soon": ("Premiere", "2027-01-02", "P0D", "upcoming"),
          "long": ("Long", "2026-12-20", "PT1H2M", "none")}


@pytest.fixture
def api(monkeypatch):
    asked = types.SimpleNamespace(found=["c1", "c3", "c2", "c4"], lists={"UULF2": ["soon", "old", "new"]}, did=[])

    def get(what, **q):
        asked.did.append((what, q))
        if what == "search":
            return [{"id": {"channelId": c}} for c in asked.found]
        if what == "channels":
            return [{"id": c, "snippet": {"title": CHANNELS[c][0]}, "statistics": {"subscriberCount": str(CHANNELS[c][1])},
                     "contentDetails": {"relatedPlaylists": {"uploads": "UU" + c[1:]}}} for c in reversed(q["id"].split(","))]
        if what == "playlistItems":
            if q["playlistId"] not in asked.lists:
                raise urllib.error.HTTPError("u", 404, "not found", {}, None)
            return [{"contentDetails": {"videoId": v}} for v in asked.lists[q["playlistId"]]]
        rows = [(v, *VIDEOS[v]) for v in q["id"].split(",")]
        return [{"id": v, "snippet": {"title": title, "publishedAt": day + "T10:00:00Z", "liveBroadcastContent": live},
                 "contentDetails": {"duration": lasts}} for v, title, day, lasts, live in rows]
    monkeypatch.setattr(youtube, "_get", get)
    return asked


def test_the_newest_of_the_channel_with_that_name(api):
    assert youtube.newest("Uzi") == {"title": "New", "url": "https://www.youtube.com/watch?v=new", "channel": "UZI", "day": "2026-12-26"}


def test_without_the_list_of_long_videos_shorts_are_left_out(api):
    api.lists = {"UU2": ["short", "new", "long"]}
    assert youtube.newest("Uzi")["title"] == "New"
    api.lists = {"UU2": ["short"]}
    assert youtube.newest("Uzi")["title"] == "Short"                        # there is nothing else
    api.lists = {"UU2": ["soon"]}
    assert youtube.newest("Uzi") is None


@pytest.mark.parametrize("name, found, channel", [
    ("uzi", ["c1", "c2"], "UZI"), ("Vert", ["c1", "c2"], "Lil Uzi Vert"), ("Uzi", ["c4"], "Uzi - Topic"),
    ("Uzi", ["c4", "c1"], "Lil Uzi Vert"), ("Mert Bahar Official", ["c1", "c5"], "Mert Bahar")])
def test_which_channel(api, name, found, channel):
    api.found = found
    assert youtube.channel(name)["snippet"]["title"] == channel


def test_nobody_of_that_name(api):
    api.found = []
    assert youtube.newest("nobody") is None


@pytest.mark.parametrize("where", ["search", "playlistItems"])
def test_other_faults_are_not_hidden(api, monkeypatch, where):
    get = youtube._get

    def broken(what, **q):
        if what == where:
            raise urllib.error.HTTPError("u", 403, "quota", {}, None)
        return get(what, **q)
    monkeypatch.setattr(youtube, "_get", broken)
    with pytest.raises(urllib.error.HTTPError):
        youtube.newest("Uzi")


def test_no_key(monkeypatch):
    monkeypatch.setattr(youtube, "setting", lambda name: "")
    with pytest.raises(LookupError):
        youtube._get("search")


@pytest.mark.parametrize("said, whose", [
    ("play the newest video of Uzi", "Uzi"), ("Open the latest video by Blok3 on YouTube.", "Blok3"),
    ("watch MKBHD's latest video", "MKBHD"), ("Uzi'nin en son videosunu aç", "Uzi"), ("youtube'dan uzinin en yeni klibini aç", "uzi"),
    ("can you play the last video of Uzi please", "Uzi"), ("Barış Özcan'ın son videosunu açar mısın", "Barış Özcan"),
    ("play the last song", None), ("open the last video", None),
    ("son videoyu aç", None), ("play the newest song of Uzi", None), ("open the last mail", None), ("play last christmas", None),
    ("son videosunu aç", None)])
def test_whose_newest_video_he_wants(said, whose):
    assert youtube.asked(said) == whose


VIDEOS_HE_WANTS = {
    "Play Uzi's newest video and play it on full screen.": ("newest", "Uzi", True),
    "Go to YouTube and find the newest video of Uzi and play it in full screen.": ("newest", "Uzi", True),
    "Go to YouTube, find the newest video of Uzi and play it": ("newest", "Uzi", False),
    "go to youtube, search for Uzi and open the newest video": ("newest", "Uzi", False),
    "Uzi'nin en son videosunu aç ve tam ekran yap": ("newest", "Uzi", True),
    "Uzi'nin en son videosunu tam ekran aç": ("newest", "Uzi", True),
    "youtube'a gir, uzinin en yeni klibini aç": ("newest", "uzi", False),
    "youtube'a gir, mert bahar ara, en son videosunu aç": ("newest", "mert bahar", False),
    "play lofi beats on youtube": ("first", "lofi beats", False), "open youtube and play lofi beats": ("first", "lofi beats", False),
    "play lofi beats on youtube in full screen": ("first", "lofi beats", True), "open youtube lofi beats": ("first", "lofi beats", False),
    "play Arabadan music video": ("first", "Arabadan", False), "play the Arabadan video on full screen": ("first", "Arabadan", True),
    "uzi arabadan klibini aç": ("first", "uzi arabadan", False), "uzi arabadan videosunu tam ekran oynat": ("first", "uzi arabadan", True)}
NOT_BY_NAME = """play Get Lucky|play Video Games|play the video|open the second video|ikinci videoyu aç|bu videoyu aç|son videoyu aç
play that video|make it full screen|tam ekran yap|play the last song|open youtube|go to youtube|youtube aç
play some music|youtube'a gir, uzi ara, ikinci videoyu aç|open the last video|son klibi aç|videoyu tam ekran yap
play last christmas|play Search and Destroy|open the newest mail|open youtube and|pause the video
play the second video in full screen|play Uzi's newest video and like it"""


def test_which_video_he_wants():
    assert {t: youtube.wants(t) for t in VIDEOS_HE_WANTS} == VIDEOS_HE_WANTS
    assert [t for t in re.split(r"[|\n]", NOT_BY_NAME) if youtube.wants(t)] == []


@pytest.mark.parametrize("sizes, pressed", [([0.98, 1.0], 1), ([0.98, 0.98, 0.98, 1.0], 2), ([1.0], 1), ([0.98], 3)])
def test_full_screen_is_pressed_until_it_is(monkeypatch, sizes, pressed):
    """The player takes no key before it is ready, and the title of the page comes some seconds after the page."""
    now, titles = [0.0], ["Old - YouTube", "youtube.com/watch", "YouTube", "New one - YouTube"]
    desk = types.SimpleNamespace(keys=[], about=lambda w: ("brave.exe", titles[min(int(now[0] / 1.5), 3)] + " - Brave"),
                                 show=lambda w: True, share=lambda w: sizes.pop(0) if len(sizes) > 1 else sizes[0])
    desk.press = lambda keys, times: desk.keys.append((keys, now[0]))
    monkeypatch.setattr(youtube, "time", types.SimpleNamespace(time=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s)))
    monkeypatch.setattr(youtube.browser, "_browser", lambda d: 1)
    youtube._press_f(desk, "Old - YouTube - Brave")
    assert [k for k, _ in desk.keys] == [(0x46,)] * pressed and desk.keys[0][1] >= 4.5 + 1.5


def test_full_screen_only_after_a_video_was_opened(monkeypatch):
    began = []
    monkeypatch.setattr(youtube.browser, "_desk", lambda: types.SimpleNamespace(about=lambda w: ("brave.exe", "Old")))
    monkeypatch.setattr(youtube.browser, "_browser", lambda d: 1)
    monkeypatch.setattr(youtube, "_press_f", lambda desk, before: began.append(before))
    assert youtube.in_full_screen(lambda: "I found nothing on YouTube.") == "I found nothing on YouTube." and not began
    assert youtube.in_full_screen(lambda: "Opening the video: New.") == "Opening the video: New, in full screen."
    assert began == ["Old"]


def test_the_seconds_of_a_duration():
    assert [youtube._seconds(d) for d in ("PT31S", "PT2M58S", "PT1H2M", "P1DT1S", "P0D", None, "x")] == [31, 178, 3720, 86401, 0, 0, 0]
