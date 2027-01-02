"""Laptop commands: local_commands.py must keep understanding every phrase below the same way, greet the same way,
and stay silent for WhatsApp commands."""
import importlib.util
import os
import sys
import threading
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
NEW = os.path.join(HERE, "..", "local_commands.py")
# what every phrase does: frozen from the version checked against the pre-cleanup app on 17 Dec (its old file
# is gone now). A change here must be on purpose.
EXPECTED = {
    'pause': [('control', 'pause', None)],
    'stop the music': [('control', 'pause', None)],
    'resume': [('control', 'resume', None)],
    'continue': [('control', 'resume', None)],
    'play the music': [('control', 'resume', None)], 'müziği aç': [('control', 'resume', None)],
    'play music': [('favourites',)], 'Play some music.': [('favourites',)], 'müzik aç': [('favourites',)], 'Müzik çal.': [('favourites',)],
    'play music by uzi': [('spotify', 'music by uzi')], 'play something just like this': [('spotify', 'something just like this')],
    'next': [('control', 'next', None)],
    'skip the song': [('control', 'next', None)],
    'previous': [('control', 'previous', None)],
    'last song': [('control', 'previous', None)],
    'volume 40': [('control', 'volume', 40)],
    'set volume to 75 percent': [('control', 'volume', 75)],
    'volume 30%': [('control', 'volume', 30)],
    'louder': [('control', 'louder', None)],
    'turn it down': [('control', 'quieter', None)],
    'volume up': [('control', 'louder', None)],
    'play get lucky on spotify': [('spotify', 'get lucky')],
    'spotify play blinding lights': [('spotify', 'blinding lights')],
    'play uzi dene': [('spotify', 'uzi dene')],
    'put on lose yourself': [('spotify', 'lose yourself')],
    'play despacito on youtube': [('youtube', 'despacito')],
    'youtube play lo-fi beats': [('youtube', 'lo-fi beats')],
    'open youtube music video': [('youtube', 'music video')],
    'search youtube for cats': [('browser', 'https://www.youtube.com/results?search_query=cats')],
    'open tradingview': [('open', 'tradingview')],
    'open bingx': [('open', 'bingx')],
    'open calculator': [('open', 'calculator')],
    'open gmail': [('open', 'gmail')],
    'open some unknown song': [('open', 'some unknown song')],
    'OpenMertcan Bahar': [('open', 'Mertcan Bahar')],
    'playUzi': [('spotify', 'Uzi')],
    'peace': [('control', 'pause', None)],
    'paws': [('control', 'pause', None)],
    'presume': [('control', 'resume', None)],
    'next one': [('control', 'next', None)],
    'pase': [('control', 'pause', None)],
    'skipp': [],
    'durdur': [('control', 'pause', None)],
    'müziği durdur': [('control', 'pause', None)],
    'devam et': [('control', 'resume', None)],
    'sonraki şarkı': [('control', 'next', None)],
    'geç': [('control', 'next', None)],
    'önceki': [('control', 'previous', None)],
    'sesi aç': [('control', 'louder', None)],
    'sesi kıs': [('control', 'quieter', None)],
    'sesi 40 yap': [('control', 'volume', 40)],
    'sesi düşür': [('control', 'quieter', None)],
    'ses yüzde 20': [('control', 'volume', 20)],
    'anarchy high çal': [('spotify', 'anarchy high')],
    "uzi'yi çalar mısın": [('spotify', 'uzi')],
    'çal: blok3 sokak': [('spotify', 'blok3 sokak')],
    'youtube aç': [('open', 'youtube')],
    "tradingview'i aç": [('open', 'tradingview')],
    "what's the weather": [],
    "open the DOGE trade": [],
    "please open my doge position": [],
    "olur": [],
    # the server's own words: "usage" paused the music until 29 Dec
    "usage": [], "usage?": [], "credits": [], "health": [], "memory?": [], "quota": [], "draft?": [], "cancel": [], "evet": [],
    "result": [], "exit": [], "text": [], "trade durum": [], "trade gir INJ long": [], "trade kapat": [], "takibi durdur": [], "mola": [],
    "pausee": [('control', 'pause', None)], "resum": [('control', 'resume', None)], "loudr": [('control', 'louder', None)],
    'remind me to study': [],
    'hello jarvis': [],
    'wake up jarvis': [('open', 'tradingview'), ('open', 'bingx')],
}


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    calls = []
    mod.spotify_play = lambda q: calls.append(("spotify", q)) or "spotify"
    mod.youtube_play = lambda q: calls.append(("youtube", q)) or "youtube"
    mod.real_favourites, mod.favourites_play = mod.favourites_play, lambda: calls.append(("favourites",)) or "favourites"
    mod._control = lambda a, v=None: calls.append(("control", a, v)) or "control"
    mod.open_target = lambda n: calls.append(("open", n)) or "open"
    mod.webbrowser = type(sys)("fake_webbrowser")             # own fake per module (the real one is shared)
    mod.webbrowser.open = lambda url: calls.append(("browser", url))
    # a clock of its own: without a pause in the shared one, the loops of every other test file would run on without a rest
    mod.time = type(sys)("fake_time")
    mod.time.__dict__.update(vars(time), sleep=lambda s: None)
    mod._say_now = lambda t: None
    return mod, calls


def run(mod, calls, phrase):
    del calls[:]
    reply = mod.handle(phrase)
    return reply, list(calls)


def test_the_newest_video_of_a_channel(monkeypatch):
    """30 Dec: "the newest video of ..." opened the first one of the search."""
    mod, calls = load(NEW, "lc_newest")
    found = {"title": "New one", "url": "https://www.youtube.com/watch?v=n", "channel": "UZI", "day": "2026-12-26"}
    monkeypatch.setattr(mod.youtube, "newest", lambda name: found if name == "Uzi" else None)
    reply, did = run(mod, calls, "Uzi'nin en son videosunu aç")
    assert reply == "Opening the newest video of UZI: New one." and did == [("browser", found["url"])] and mod.music_on(reply)
    assert run(mod, calls, "play the latest video of nobody") == ("youtube", [("youtube", "nobody")])

    def fails(name):
        raise OSError("no internet")
    monkeypatch.setattr(mod.youtube, "newest", fails)
    assert run(mod, calls, "play the newest video of Uzi") == ("youtube", [("youtube", "Uzi")])


def test_a_video_is_no_song(monkeypatch):
    """30 Dec: "Play Uzi's, uh, newest video and play it on full screen" started a song on Spotify."""
    mod, calls = load(NEW, "lc_video")
    full = []
    monkeypatch.setattr(mod.youtube, "newest", lambda name: {"title": "New", "url": "u", "channel": "UZI", "day": ""})
    monkeypatch.setattr(mod.youtube, "in_full_screen", lambda go: full.append(1) or go())
    assert run(mod, calls, "Play Uzi's newest video and play it on full screen.")[1] == [("browser", "u")] and full == [1]
    assert run(mod, calls, "play lofi on youtube in full screen")[1] == [("youtube", "lofi")] and len(full) == 2
    assert run(mod, calls, "play Uzi's newest video and like it") == (None, [])                    # the server's
    for song in ("Video Games", "Video Killed the Radio Star", "Get Lucky"):
        assert run(mod, calls, "play " + song)[1] == [("spotify", song)]


@pytest.mark.parametrize("said, video, song, did", [
    ("pause", True, False, "pause the video"), ("durdur", True, False, "pause the video"), ("continue", True, False, "resume the video"),
    ("pause", True, True, ("control", "pause", None)), ("pause", False, False, ("control", "pause", None)),
    ("pause the music", True, False, ("control", "pause", None)), ("resume the song", True, False, ("control", "resume", None)),
    ("müziği aç", True, False, ("control", "resume", None))])
def test_pause_means_what_is_playing(monkeypatch, said, video, song, did):
    mod, calls = load(NEW, "lc_pause")
    monkeypatch.setattr(mod.browser, "command", lambda text: calls.append(text) or "Paused." if text.endswith("the video") else None)
    monkeypatch.setattr(mod.browser, "video_in_front", lambda: video)
    mod._song_plays = lambda: song
    assert run(mod, calls, said)[1] == [did]


def test_new_file_has_no_layered_patches():
    src = open(NEW, encoding="utf-8").read()
    assert "_orig_" not in src and "greetings v2" not in src and "slack" not in src.lower()
    assert src.index("def handle(") < src.index('if __name__ == "__main__":')   # usable when run directly


def test_every_phrase_is_understood_as_before():
    m, c = load(NEW, "lc_all")
    for phrase, calls in EXPECTED.items():
        assert run(m, c, phrase)[1] == calls, phrase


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


def test_words_about_trades_go_to_the_server():
    """28 Dec: typed on the laptop, "işlemi aç" would have opened a YouTube video."""
    lc, calls = load(NEW, "lc_trades")
    for said in ("trade durum", "trade gir ARC", "trade dur", "trade kapat ARC", "işlemi aç", "işlem kapat", "bu işlemi aç", "o poza gir",
                 "İşlem durum", "trade'i aç"):
        assert run(lc, calls, said) == (None, []), said
    for said in ("tradingview aç", "open tradingview", "spotify aç", "play trade it", "durdur"):
        assert run(lc, calls, said)[1], said


def test_while_music_plays_he_is_only_heard_after_hey_jarvis():
    m, _ = load(NEW, "lc_music")
    asked, now = [], [1000.0]
    m.time = type(sys)("t")
    m.time.time = lambda: now[0]
    state = {"is_playing": False}
    m._spotify = lambda method, path: asked.append(path) or dict(state)
    assert not m.music_on("") and asked == ["/me/player"]
    for reply in ("Playing Bahar.", "Resuming.", "Next track.", "Previous track.", "Already playing, sir.",
                  "I sent it to Spotify but it did not start.", "Opening the top YouTube result for x.", "Searching YouTube for x."):
        m._sound[0] = 0.0
        assert m.music_on(reply), reply                           # Spotify itself knows it a second later
    assert len(asked) == 1
    m.music_on("Resuming.")
    now[0] += 31
    assert not m.music_on("")                                     # he stopped it himself: Spotify says so
    state["is_playing"] = True
    assert m.music_on("") and m.music_on("Volume 40 percent.")    # started by hand, or a question in the middle of a song
    assert not m.music_on("Paused.")
    m._spotify = lambda *a: 1 / 0
    assert m.music_on("") is False                                # no Spotify: the short window stays as it was
    m.music_on("Opening the top YouTube result for x.")
    now[0] += 500
    assert m.music_on("")


def test_a_slow_spotify_does_not_keep_the_microphone_waiting():
    m, _ = load(NEW, "lc_slow")
    gate = threading.Event()
    m._spotify = lambda *a: gate.wait(20)
    t0 = time.time()
    assert m.music_on("") is False and time.time() - t0 < 5
    gate.set()


class Spotify:
    """What is on, and what it was asked to do; deaf: how many times it ignores "play"."""

    def __init__(self, deaf=0, broken=0):
        self.on, self.did, self.deaf, self.broken = {}, [], deaf, broken

    def __call__(self, method, path, params=None, body=None):
        if method == "GET":
            return self.on
        self.did.append((path.rsplit("/", 1)[1], (params or {}).get("state") or (body or {}).get("context_uri", "")))
        if path.endswith("/play") and self.broken:
            self.broken -= 1
            raise RuntimeError("Spotify 404: not yet")
        if path.endswith("/play") and self.deaf:
            self.deaf -= 1
        elif path.endswith("/play"):
            self.on = {"is_playing": True, "context": {"type": "playlist", "uri": body["context_uri"]}}
        return {}


def player(tmp_path, **k):
    m, calls = load(NEW, "lc_needle")
    m.PLAYLIST, m._spotify, m._ensure_device, m._greet = str(tmp_path / "p.txt"), Spotify(**k), lambda: "pc", lambda *a: calls.append(a[0])
    return m, calls


def test_drop_my_needle_plays_his_playlist_from_a_random_song(tmp_path):
    m, calls = player(tmp_path)
    assert "this is my playlist" in m.handle("Drop my needle.") and not m._spotify.did and not calls          # not known yet
    for on in ({}, {"context": None}, {"context": {"type": "album", "uri": "spotify:album:1"}}):
        m._spotify.on = on
        assert m.handle("This is my playlist.").startswith("I see no playlist")
    m._spotify.on = {"is_playing": True, "context": {"type": "playlist", "uri": "spotify:playlist:his"}}
    assert m.handle("This is my playlist.").startswith("Noted, sir")
    for said in ("Drop my needle.", "drop the needle", "Play my playlist", "shuffle my playlist, please", "Play my music",
                 "Drop the beat, Jarvis", "put on my songs on shuffle"):
        m._spotify.on, m._spotify.did = {}, []
        calls.clear()
        assert m.handle(said) == "Playing your playlist." and calls == ["music"], said
        assert m._spotify.did == [("play", "spotify:playlist:his"), ("shuffle", "true"), ("next", "")]
    assert m.music_on("Playing your playlist.")


@pytest.mark.parametrize("k, plays, reply", [({"deaf": 1}, 2, "Playing your playlist."), ({"broken": 1}, 2, "Playing your playlist."),
                                             ({"deaf": 9}, 2, "I sent it to Spotify but it did not start.")])
def test_a_spotify_that_has_just_started_is_asked_twice(tmp_path, k, plays, reply):
    m, _ = player(tmp_path, **k)
    m._spotify.on = {"is_playing": True, "context": {"type": "album", "uri": "spotify:album:before"}}       # that is no answer to it
    (tmp_path / "p.txt").write_text("spotify:playlist:his")
    assert m.handle("drop my needle") == reply and [d[0] for d in m._spotify.did].count("play") == plays


@pytest.mark.parametrize("said", ["play my favorite song", "play needle and thread", "drop my position", "this is my song", "play music",
                                  "my playlist is boring"])
def test_what_does_not_mean_his_playlist(said):
    assert not load(NEW, "lc_n")[0].NEEDLE.fullmatch(said) and not load(NEW, "lc_n")[0].THIS_ONE.fullmatch(said)


@pytest.mark.parametrize("said", [
    "play some music", "Play music.", "play some good music", "play a song", "put on some music", "put some music on",
    "play something I like", "play my favorites", "play one of my favourite songs", "play some music on Spotify",
    "open Spotify and play some music", "Can you play some music?", "müzik aç", "Müzik açar mısın?", "biraz müzik çalsana",
    "bana güzel bir şarkı aç", "bir şeyler çal", "bi şey çal", "sevdiğim bir şey çal", "sevdiğim şarkılardan çal",
    "sevdiklerimden çal", "en çok dinlediklerimden çal", "müzik çalar mısın", "müzik açabilir misin lütfen"])
def test_some_music_is_what_he_likes(said):
    mod, calls = load(NEW, "lc_some")
    assert mod.handle(said) == "favourites" and calls == [("favourites",)]


@pytest.mark.parametrize("said", [
    "play the music", "play music of the night", "play a song for you", "play something in the way", "müziği aç", "sesi aç",
    "müziğin sesini aç", "ışığı aç", "play my playlist", "stop the music", "play songs about jane"])
def test_what_is_no_wish_for_just_some_music(said):
    mod, calls = load(NEW, "lc_other")
    mod.playlist_play = lambda: "his playlist"
    mod.handle(said)
    assert ("favourites",) not in calls


class Likes(Spotify):
    """Tells what he listens to most, once it may."""

    def __init__(self, short=(), medium=(), refused="", **k):
        super().__init__(**k)
        self.top, self.refused = {"short_term": short, "medium_term": medium}, refused

    def __call__(self, method, path, params=None, body=None):
        if path == "/me/top/tracks":
            if self.refused:
                raise RuntimeError(self.refused)
            assert params["limit"] == 50
            return {"items": [{"uri": u, "name": u} for u in self.top[params["time_range"]]]}
        if path.endswith("/play") and "uris" in body:
            self.did.append(("play", body["uris"]))
            self.on = {"is_playing": True, "context": None, "item": {"uri": "another number of the same song"}}
            return {}
        return super().__call__(method, path, params, body)


def liker(tmp_path, **k):
    m, calls = load(NEW, "lc_likes")
    m.PLAYLIST, m._ensure_device, m._greet = str(tmp_path / "p.txt"), lambda: "pc", lambda *a: calls.append(a[0])
    m.favourites_play, m._spotify, m.asked = m.real_favourites, Likes(**k), []
    return m, calls


def test_what_he_listens_to_most_in_another_order_every_time(tmp_path):
    short, medium = ["s%d" % i for i in range(40)], ["s%d" % i for i in range(20, 60)] + [None]
    m, calls = liker(tmp_path, short=short, medium=medium)
    orders = []
    for _ in range(3):
        m._spotify.on, m._spotify.did = {"is_playing": True, "context": {"uri": "spotify:album:before"}}, []
        assert m.handle("müzik aç") == "Playing what you like." and [d[0] for d in m._spotify.did] == ["play"]
        orders.append(m._spotify.did[0][1])
        assert len(set(orders[-1])) == len(orders[-1]) == 50 and set(orders[-1]) <= {"s%d" % i for i in range(60)}
    assert orders[0] != orders[1] != orders[2] and calls == ["music"] * 3 and m.music_on("Playing what you like.")


NO = 'Spotify 403: {"error": {"status": 403, "message": "Insufficient client scope"}}'


def test_spotify_asks_him_once_and_then_the_music_starts(tmp_path):
    m, calls = liker(tmp_path, short=["s1"], refused=NO)
    pressed, opened = threading.Event(), []

    def auth():
        opened.append(1)
        assert pressed.wait(5)
        m._spotify.refused = ""
    m.spotify_auth = auth
    assert "green button" in m.handle("play some music") and "green button" in m.handle("play some music")       # he is not kept waiting
    pressed.set()
    for _ in range(200):
        if m._spotify.did and not m._asking.locked():
            break
        time.sleep(0.01)
    assert opened == [1] and m._spotify.did == [("play", ["s1"])]
    assert m.handle("play some music") == "Playing what you like." and opened == [1]


def test_when_he_does_not_press_it_is_asked_again_and_when_spotify_never_tells_his_playlist_plays(tmp_path):
    m, calls = liker(tmp_path, refused=NO)
    opened = []

    def not_pressed():
        opened.append(1)
        raise RuntimeError("Spotify authorization failed: no code")

    def ends():
        for _ in range(200):
            if not m._asking.locked():
                return
            time.sleep(0.01)
    m.spotify_auth = not_pressed
    for n in (1, 2):
        assert "green button" in m.handle("play some music")
        ends()
        assert len(opened) == n and not m._spotify.did
    (tmp_path / "p.txt").write_text("spotify:playlist:his")
    m.spotify_auth = lambda: opened.append(1)
    m.handle("play some music")
    ends()
    assert len(opened) == 3 and m._spotify.did[0] == ("play", "spotify:playlist:his")                            # no second page
    m._spotify.refused = "Spotify 500: later"
    assert m.handle("play some music").startswith("Something went wrong") and len(opened) == 3
    m._spotify = Likes()                                          # a new account: nothing known yet
    assert m.handle("play some music") == "Playing your playlist."


def test_the_permission_names_what_he_listens_to():
    assert "user-top-read" in load(NEW, "lc_scope")[0].SCOPES.split()


def test_what_is_no_song_is_not_looked_for_on_youtube():
    lc, calls = load(NEW, "lc_things")
    for said in ("open my mail", "open the list", "open my tasks", "takvimi aç", "alarmı aç", "listeyi aç", "ışığı aç", "karnım aç",
            "ben aç",
                 "çok aç", "open the door", "play a quiz with me", "notlarımı aç", "telefonu aç", "moodle aç", "şunu çal",
                         "bunu çalar mısın"):
        assert run(lc, calls, said) == (None, []), said
    for said, what in (("open the weeknd", "the weeknd"), ("Mertcan Bahar aç", "Mertcan Bahar"),
                       ("open gmail", "gmail"), ("open spotify", "spotify")):
        assert run(lc, calls, said)[1] == [("open", what)], said
    assert run(lc, calls, "youtube da redox videosu aç")[1] == [("youtube", "redox")]
    assert run(lc, calls, "play game of thrones theme")[1] == [("spotify", "game of thrones theme")]
