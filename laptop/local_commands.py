"""Commands the laptop runs itself, without the server: Spotify, YouTube, opening sites and apps, volume,
"wake up". Turkish and mixed commands are mapped to English first. Spoken greetings ("Welcome home, sir")
come from here too; commands arriving from WhatsApp (pc_remote) are QUIET and never speak on the PC.
Run directly:  python local_commands.py auth | devices | <command text>"""
import base64
import datetime
import difflib
import functools
import hashlib
import json
import os
import random
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import HTTPServer, BaseHTTPRequestHandler

import browser
import voice_id
import youtube
from common import DATA, setting

TOKEN_FILE = os.path.join(DATA, "spotify_token.json")
PLAYLIST = os.path.join(DATA, "playlist.txt")          # his own one, see "drop my needle"
REDIRECT = "http://127.0.0.1:8888/callback"
SCOPES = "user-modify-playback-state user-read-playback-state user-top-read"

# Sites Jarvis may open by voice ("open tradingview"). Add your own lines here.
SITES = {
    "youtube": "https://www.youtube.com",
    "binance": "https://www.binance.com",
    "hyperliquid": "https://app.hyperliquid.xyz/trade",
    "bingx": "https://bingx.com/en/perpetual/BTC-USDT",
    "tradingview": "https://www.tradingview.com/chart/",
    "gmail": "https://mail.google.com",
    "github": "https://github.com",
    "claude": "https://claude.ai",
    "google": "https://www.google.com",
    "googlemaps": "https://maps.google.com",
    "googledrive": "https://drive.google.com",
    "translate": "https://translate.google.com",
    "whatsapp": "https://web.whatsapp.com",
    "x": "https://x.com",
    "twitter": "https://x.com",
    "instagram": "https://www.instagram.com",
    "reddit": "https://www.reddit.com",
    "netflix": "https://www.netflix.com",
    "wikipedia": "https://www.wikipedia.org",
    "linkedin": "https://www.linkedin.com",
    "chatgpt": "https://chatgpt.com",
    "amazon": "https://www.amazon.it",
}
# Programs Jarvis may start ("open calculator"). A value with a colon is a protocol link.
APPS = {"spotify": "spotify:", "calculator": "calc", "notepad": "notepad", "code": "code"}
# What "wake up" opens.
WAKE_UP = ["tradingview", "bingx"]
FIXMAP = {"peace": "pause", "paws": "pause", "pores": "pause", "pose": "pause",
          "pours": "pause", "presume": "resume", "next one": "next", "pass": "pause",
          "pausch": "pause", "paus": "pause", "pas": "pause", "pawns": "pause", "passed": "pause"}


# ---------------------------------------------------------------- spoken greetings
GREET_FILE = os.path.join(DATA, "greet_state.json")
WAKE_LATER = ["Welcome back to work, sir.", "Back to work, sir.", "Right on schedule, sir."]
MUSIC_LATER = ["Where were we, sir?", "Shall we pick up where we left off, sir?", "Back to the music, sir."]
VIDEO_LINES = ["Enjoy the show, sir.", "Enjoy watching, sir.", "Enjoy, sir."]
QUIET = threading.local()     # set by pc_remote: commands from WhatsApp don't talk out loud on the PC


def _greet_count(kind):
    """How often 'kind' happened today before now (a day starts at 05:00), and count this one."""
    day = (datetime.datetime.now() - datetime.timedelta(hours=5)).strftime("%Y-%m-%d")
    try:
        with open(GREET_FILE, "r", encoding="utf-8") as f:
            st = json.load(f)
    except Exception:
        st = {}
    if st.get("day") != day:
        st = {"day": day}
    n = int(st.get(kind, 0))
    st[kind] = n + 1
    try:
        os.makedirs(os.path.dirname(GREET_FILE), exist_ok=True)
        with open(GREET_FILE, "w", encoding="utf-8") as f:
            json.dump(st, f)
    except Exception:
        pass
    return n


def _say_now(text):
    if getattr(QUIET, "on", False):
        return
    for name in ("__main__", "jarvis_app"):
        fn = getattr(sys.modules.get(name), "say", None)
        if callable(fn):
            try:
                fn(text)
            except Exception as e:
                print("greeting speak failed:", e, flush=True)
            return
    print("greeting: say() not found", flush=True)


def _greet(kind, first, later):
    try:
        n = _greet_count(kind) if kind else 1
        _say_now(first if n == 0 else random.choice(later))
    except Exception as e:
        print("greeting failed:", e, flush=True)


def _post_form(url, data):
    body = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def _get_json(url):
    with urllib.request.urlopen(url, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


class _Callback(BaseHTTPRequestHandler):
    result = {}

    def do_GET(self):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        _Callback.result = {k: v[0] for k, v in q.items()}
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"<html><body style='font-family:sans-serif'>Jarvis is connected to Spotify. "
                         b"You can close this tab.</body></html>")

    def log_message(self, *args):
        pass


def _save_token(tok, old=None):
    data = {
        "access_token": tok["access_token"],
        "refresh_token": tok.get("refresh_token") or (old or {}).get("refresh_token", ""),
        "expires_at": time.time() + int(tok.get("expires_in", 3600)) - 60,
    }
    os.makedirs(DATA, exist_ok=True)
    with open(TOKEN_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f)


def spotify_auth():
    cid = setting("SPOTIFY_CLIENT_ID")
    if not cid:
        raise RuntimeError("SPOTIFY_CLIENT_ID is missing in laptop.env")
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(12)
    url = "https://accounts.spotify.com/authorize?" + urllib.parse.urlencode({
        "client_id": cid, "response_type": "code", "redirect_uri": REDIRECT, "scope": SCOPES,
        "code_challenge_method": "S256", "code_challenge": challenge, "state": state})
    srv = HTTPServer(("127.0.0.1", 8888), _Callback)
    srv.timeout = 180
    webbrowser.open(url)
    srv.handle_request()
    srv.server_close()
    res = _Callback.result
    if res.get("state") != state or "code" not in res:
        raise RuntimeError("Spotify authorization failed: " + str(res.get("error", "no code")))
    tok = _post_form("https://accounts.spotify.com/api/token", {
        "grant_type": "authorization_code", "code": res["code"], "redirect_uri": REDIRECT,
        "client_id": cid, "code_verifier": verifier})
    _save_token(tok)


def _token():
    try:
        with open(TOKEN_FILE, encoding="utf-8") as f:
            tok = json.load(f)
    except (FileNotFoundError, ValueError):
        raise RuntimeError("Spotify is not connected yet. Run: python local_commands.py auth")
    if time.time() >= tok["expires_at"]:
        new = _post_form("https://accounts.spotify.com/api/token", {
            "grant_type": "refresh_token", "refresh_token": tok["refresh_token"], "client_id": setting("SPOTIFY_CLIENT_ID")})
        _save_token(new, tok)
        return new["access_token"]
    return tok["access_token"]


def _spotify(method, path, params=None, body=None):
    url = "https://api.spotify.com/v1" + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    if body is not None:
        data = json.dumps(body).encode()
    else:
        data = b"" if method in ("PUT", "POST") else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Authorization": "Bearer " + _token(), "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read().decode()
            if os.environ.get("JARVIS_DEBUG"):
                print("spotify", method, path, r.status, raw[:150], flush=True)
            if not raw:
                return {}
            try:
                return json.loads(raw)
            except ValueError:
                return {}
    except urllib.error.HTTPError as e:
        raise RuntimeError("Spotify " + str(e.code) + ": " + e.read().decode()[:200])


def _device():
    devs = _spotify("GET", "/me/player/devices").get("devices", [])
    for d in devs:
        if d.get("type") == "Computer" and d.get("is_active"):
            return d["id"]
    for d in devs:
        if d.get("type") == "Computer":
            return d["id"]
    return None


def _ensure_device():
    dev = _device()
    if dev:
        return dev
    try:
        os.startfile("spotify:")
    except Exception:
        pass
    for _ in range(15):
        time.sleep(1)
        dev = _device()
        if dev:
            return dev
    return None


def spotify_play(query):
    _greet("music", "Welcome home, sir.", MUSIC_LATER)
    res = _spotify("GET", "/search", {"q": query, "type": "track", "limit": 5})
    items = res.get("tracks", {}).get("items", [])
    if not items:
        return "I could not find " + query + " on Spotify."
    ql = query.lower()

    def score(it):
        cand = (it["name"] + " " + it["artists"][0]["name"]).lower()
        return difflib.SequenceMatcher(None, ql, cand).ratio() + (0.3 if it["name"].lower() in ql else 0.0)

    t = max(items, key=score)
    dev = _ensure_device()
    if not dev:
        return "I could not reach Spotify. Please open it once."

    def plays():
        for _ in range(8):
            time.sleep(1)
            st = _spotify("GET", "/me/player") or {}
            item = st.get("item") or {}
            if st.get("is_playing") and (item.get("uri") == t["uri"] or item.get("name") == t["name"]):
                return True
        print("not playing yet:", st.get("is_playing"), item.get("name"), flush=True)
        return False
    for again in (False, True):      # Spotify just started: it often ignores the first play request
        try:
            _spotify("PUT", "/me/player/play", {"device_id": dev}, {"context_uri": t["album"]["uri"], "offset": {"uri": t["uri"]}})
        except RuntimeError as e:
            if not again:
                raise
            print("retry failed:", e, flush=True)
        if plays():
            return "Playing " + re.sub(r"\s*[\(\[].*", "", t["name"]) + "."
    return "I sent it to Spotify but it did not start."


# "Drop my needle", as Tony Stark says it: his playlist, every time from another song.
NEEDLE = re.compile(r"(?:(?:hey|ok|okay|please|jarvis),? )*(?:drop (?:my|the|a|me the|me a) (?:needles?|needless|noodles?|beat)|"
                    r"(?:play|start|shuffle|put on) my (?:playlist|music|songs)(?:,? (?:on shuffle|shuffled?|randomly|at random))?)"
                    r"(?:,? (?:please|jarvis|sir))*", re.I)
THIS_ONE = re.compile(r"(?:(?:hey|ok|okay|please|jarvis),? )*(?:(?:this|that)(?: is|['’]?s) my playlist|"
                      r"(?:save|remember|use) this playlist)(?:,? (?:please|jarvis|sir))*", re.I)


def playlist_is():
    """Keeps the playlist that is on now as his own: no link to copy, and Spotify needs no other permission for it."""
    on = (_spotify("GET", "/me/player") or {}).get("context") or {}
    if on.get("type") not in ("playlist", "collection") or not on.get("uri"):
        return "I see no playlist on Spotify right now, sir. Start yours and tell me again."
    with open(PLAYLIST, "w", encoding="utf-8") as f:
        f.write(on["uri"])
    return "Noted, sir. Say drop my needle, and I shuffle it."


def playlist_play():
    try:
        with open(PLAYLIST, encoding="utf-8") as f:
            uri = f.read().strip()
    except OSError:
        uri = ""
    if not uri:
        return "I do not know your playlist yet, sir. Start it on Spotify and tell me: this is my playlist."
    _greet("music", "Welcome home, sir.", MUSIC_LATER)
    wrong = _start({"context_uri": uri}, lambda st: (st.get("context") or {}).get("uri") == uri)
    if wrong:
        return wrong
    _spotify("PUT", "/me/player/shuffle", {"state": "true"})
    _spotify("POST", "/me/player/next")          # it begins with the first song: go to a random one
    return "Playing your playlist."


def _start(what, is_on):
    """Asks Spotify to play; "" when it does, otherwise what he is told. It has often just started, and then ignores the first request."""
    dev = _ensure_device()
    if not dev:
        return "I could not reach Spotify. Please open it once."
    for again in (False, True):
        try:
            _spotify("PUT", "/me/player/play", {"device_id": dev}, what)
        except RuntimeError:
            if again:
                raise
        for _ in range(8):
            time.sleep(1)
            st = _spotify("GET", "/me/player") or {}
            if st.get("is_playing") and is_on(st):
                return ""
    return "I sent it to Spotify but it did not start."


# "Play some music", "müzik aç": what he listens to most. ("Play the music" goes on with the song that was on.)
SOME_MUSIC = re.compile(
    r"(?:(?:hey|ok|okay|please|jarvis|now|can you|could you|open spotify(?: and)?),? )*(?:"
    r"(?:play|start|open|put on|turn on)(?: me)?(?: some| any| a| good| nice| random)* (?:music|songs?|tunes)|put (?:some )?music on|"
    r"(?:play|start|put on)(?: me)? (?:something|anything)(?: (?:good|nice|random|i like|i love))?|"
    r"(?:play|start|put on)(?: me)?(?: (?:some|one) of)? (?:my favou?rites?(?: (?:songs?|music|tracks?|ones))?|(?:what|the songs?) i like)|"
    r"(?:(?:bana|biraz|hadi|bir|bi|rastgele|karışık|güzel) )*(?:müzik|şarkı|(?:bir ?|bi ?)?şey(?:ler)?|"
    r"sevdiğim (?:(?:bir ?|bi ?)?şey(?:ler)?|(?:bir |bi )?şarkı\w*|müzik\w*)|(?:en )?(?:çok )?sevdiklerim(?:i|den)|en çok dinledikler\w*) "
    r"(?:aç|çal|koy|başlat|oynat)(?:sana|(?:abil|[aı])[ıi]?r mısın)?)(?:,? (?:on spotify|for me|bana|please|lütfen|jarvis|sir))*", re.I)
_asking = threading.Lock()


def favourites_play(asked=False):
    """What he has listened to most lately, in another order every time. asked: Spotify has just asked him whether it may tell that."""
    try:
        found = {}
        for span in ("short_term", "medium_term"):                # the last four weeks, the last six months
            for song in _spotify("GET", "/me/top/tracks", {"time_range": span, "limit": 50}).get("items") or []:
                found[song.get("uri")] = song.get("name")
        songs = [uri for uri in found if uri]
    except RuntimeError as e:
        if not re.match(r"Spotify 40[13]\b", str(e)):
            raise
        if not asked:
            return _ask_once()
        print("spotify does not tell what he likes:", str(e)[:200], flush=True)
        songs = []
    if not songs:
        return playlist_play()
    random.shuffle(songs)
    _greet("music", "Welcome home, sir.", MUSIC_LATER)
    # a song may be on under another number than the one asked for, but a list of songs is no album or playlist
    wrong = _start({"uris": songs[:50]}, lambda st: not st.get("context") or (st.get("item") or {}).get("uri") in songs)
    return wrong or "Playing what you like."


def _ask_once():
    """Spotify asks him once whether Jarvis may know what he listens to. It waits beside, so that he is heard meanwhile."""
    def wait():
        try:
            spotify_auth()
            print("spotify permission given:", favourites_play(asked=True), flush=True)
        except Exception as e:                                    # not pressed within three minutes: asked again the next time
            print("no spotify permission:", str(e)[:200], flush=True)
        finally:
            _asking.release()
    if _asking.acquire(blocking=False):
        threading.Thread(target=wait, daemon=True, name="spotify-permission").start()
    return "Spotify has to ask you once, sir. Press the green button in the browser, and the music starts."


def _control(action, value=None):
    try:
        return _control_raw(action, value)
    except RuntimeError as e:
        msg = str(e)
        if "NO_ACTIVE_DEVICE" in msg or "Spotify 404" in msg:
            if action in ("pause", "next", "previous"):
                return "Nothing is playing on Spotify, sir."
            dev = _ensure_device()          # Spotify was idle: wake the PC player and send it there
            if not dev:
                return "I could not reach Spotify. Please open it once."
            if action == "resume":
                _spotify("PUT", "/me/player/play", {"device_id": dev})
                return "Resuming."
            _spotify("PUT", "/me/player", None, {"device_ids": [dev], "play": False})
            time.sleep(1)
            return _control_raw(action, value)
        if "Spotify 403" in msg:               # e.g. pausing something already paused
            return ("Already paused, sir." if action == "pause" else
                    "Already playing, sir." if action == "resume" else "Spotify refused that, sir.")
        raise


def _control_raw(action, value=None):
    if action == "pause":
        _spotify("PUT", "/me/player/pause")
        return "Paused."
    if action == "resume":
        _spotify("PUT", "/me/player/play")
        return "Resuming."
    if action == "next":
        _spotify("POST", "/me/player/next")
        return "Next track."
    if action == "previous":
        _spotify("POST", "/me/player/previous")
        return "Previous track."
    if action == "volume":
        _spotify("PUT", "/me/player/volume", {"volume_percent": int(value)})
        return "Volume " + str(int(value)) + " percent."
    st = _spotify("GET", "/me/player")
    cur = int(((st or {}).get("device") or {}).get("volume_percent", 50))
    new = max(0, min(100, cur + (15 if action == "louder" else -15)))
    _spotify("PUT", "/me/player/volume", {"volume_percent": new})
    return "Volume " + str(new) + " percent."


# 29 Dec: "play some music" -> "Resuming.", and the words of the song were written down and answered as if he had said them
_SONG_ON = ("Playing ", "Resuming", "Next track", "Previous track", "Already playing", "I sent it to Spotify")
_VIDEO_ON = ("Opening the top YouTube", "Opening the newest video", "Searching YouTube")
_sound = [0.0]                # until then something started here is taken to be heard, without asking Spotify


def music_on(reply=""):
    """True while a song or a video can be heard in the room; reply is what the last command answered. Then his next words
    need "hey jarvis" again, otherwise Jarvis listens to the song."""
    if reply.startswith(("Paused", "Already paused", "Nothing is playing")):
        _sound[0] = 0.0
        return False
    if reply.startswith(_SONG_ON + _VIDEO_ON):
        _sound[0] = time.time() + (30 if reply.startswith(_SONG_ON) else 600)
    if time.time() < _sound[0]:
        return True
    return _song_plays()


def _song_plays():
    playing = []

    def look():
        try:
            playing.append((_spotify("GET", "/me/player") or {}).get("is_playing"))
        except Exception as e:                    # no Spotify, no internet: as before
            print("music unknown:", str(e)[:80], flush=True)
    t = threading.Thread(target=look, daemon=True)
    t.start()
    t.join(1.5)                                   # a slow Spotify must not keep the microphone waiting
    return bool(playing and playing[0])


def _song_or_video(action, named):
    """"Pause" with a YouTube video in front of him and no song playing means the video."""
    if not named and browser.video_in_front() and not _song_plays():
        return browser.command(action + " the video")
    return _control(action)


def youtube_play(query):
    _greet(None, "", VIDEO_LINES)
    key = setting("YOUTUBE_API_KEY")
    if not key:
        return "My YouTube key is missing."
    url = "https://www.googleapis.com/youtube/v3/search?" + urllib.parse.urlencode(
        {"part": "snippet", "maxResults": 1, "type": "video", "q": query, "key": key})
    items = _get_json(url).get("items", [])
    if not items:
        return "I found nothing on YouTube for " + query + "."
    webbrowser.open("https://www.youtube.com/watch?v=" + items[0]["id"]["videoId"])
    return "Opening the top YouTube result for " + query + "."


def newest_video(name):
    """The newest video of a channel; when that cannot be found out, the first one YouTube finds."""
    try:
        got = youtube.newest(name)
    except Exception as e:                        # (its text would hold the key)
        print("newest video unknown:", type(e).__name__, getattr(e, "code", ""), flush=True)
        got = None
    if not got:
        return youtube_play(name)
    webbrowser.open(got["url"])
    return "Opening the newest video of %s: %s." % (got["channel"], got["title"])


# what is opened in a house, in a life or on a desk, and is no song (an unknown name goes to YouTube)
NO_TITLE = re.compile(r"^(?:my|this|that|it|bu|[şs]u|o|ben\w*|[çc]ok|karn[ıi]m|bi(?:raz|r)?)\b|"
                      r"\b(?:e?-?mails?|calendar|lists?|tasks?|alarms?|doors?|lights?|windows?|phone|books?|account|files?|folders?|documents?|"
                      r"pdfs?|slides?|notes?|settings|door|curtains?|moodle|portal|sekme|kap[ıi]|[ıi][şs][ıi][kğ]|telefon|kita[pb]|hesa[pb]|konu|liste|takvim|dosya|"
                      r"klas[öo]r|ayarlar|notlar|pencere|perde|ekran|sayfa|alarm)(?:[ıiuü]|y[ıiuü]|[ıiuü]m[ıiuü]?|lar[ıi]|ler[ıi])?$", re.I)


def _known(name):
    return re.sub(r"[^a-z0-9]", "", name.lower()) in {**SITES, **APPS}


def open_target(name):
    key = re.sub(r"[^a-z0-9]", "", name.lower())
    if key in SITES:
        webbrowser.open(SITES[key])
        return "Opening " + name + "."
    if key in APPS:
        target = APPS[key]
        if ":" in target:
            os.startfile(target)
        elif shutil.which(target):
            subprocess.Popen(target, shell=True)
        else:
            return "I cannot find " + name + " on this computer."
        return "Opening " + name + "."
    # Not a known site or app name: most likely a song/video title, so try
    # YouTube before giving up (fixes "open <song name>" doing nothing).
    return youtube_play(name)


def _handle(s, low):
    if NEEDLE.fullmatch(low):
        return playlist_play()
    if THIS_ONE.fullmatch(low):
        return playlist_is()
    if low == "play some music":
        return favourites_play()
    m = re.fullmatch(r"(pause|stop)( the)?( music| song| playback)?", low)
    if m:
        return _song_or_video("pause", m.group(3))
    m = re.fullmatch(r"(resume|continue)( the)?( music| song| playback)?|play( the)( music)", low)
    if m:
        return _song_or_video("resume", m.group(3) or m.group(5))
    if re.fullmatch(r"(next|skip)( the)?( song| track)?", low):
        return _control("next")
    if re.fullmatch(r"(previous|go back)( the)?( song| track)?|last song", low):
        return _control("previous")
    m = re.fullmatch(r"(?:set )?volume (?:to )?(\d{1,3})(?: percent)?", low)
    if m:
        return _control("volume", min(100, int(m.group(1))))
    if low in ("volume up", "louder", "turn it up"):
        return _control("louder")
    if low in ("volume down", "quieter", "turn it down"):
        return _control("quieter")
    m = (re.fullmatch(r"(?:play|open|watch|put on) (.+) on youtube", s, re.I)
         or re.fullmatch(r"(?:open |go to )?youtube (?:and )?(?:play|watch|search for|open) (.+)", s, re.I)
         or re.fullmatch(r"open youtube (.+)", s, re.I))
    if m:
        return youtube_play(m.group(1))
    m = (re.fullmatch(r"(?:play|put on) (.+) on spotify", s, re.I)
         or re.fullmatch(r"(?:open )?spotify (?:and )?play (.+)", s, re.I))
    if m:
        return spotify_play(m.group(1))
    m = re.fullmatch(r"(?:search|look up|find) (?:on )?youtube (?:for )?(.+)", s, re.I)
    if m:
        webbrowser.open("https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(m.group(1)))
        return "Searching YouTube for " + m.group(1) + "."
    m = re.fullmatch(r"(?:play|put on) (.+)", s, re.I)
    if m and (youtube.NO_SONG.search(m.group(1)) or re.match(r"(?:an? )?quiz\b|a game\b|chess\b", m.group(1), re.I)):
        return None                              # 30 Dec: "play Uzi's, uh, newest video and play it on full screen" started a song
    if m:
        return spotify_play(m.group(1))
    m = re.fullmatch(r"open (.+)", s, re.I)
    if m and NO_TITLE.search(m.group(1)) and not _known(m.group(1)):
        return None                              # "open my mail", "takvimi aç", "karnım aç": no video on YouTube
    if m:
        return open_target(m.group(1))
    if low in ("wake up", "wake up jarvis"):
        _greet("wake", "Good morning, sir.", WAKE_LATER)
        for name in WAKE_UP:
            open_target(name)
            time.sleep(1)
        return "Good to have you back, sir. Your workspace is opening."
    return None


TR_RULES = [
    (r"(?:müziği |şarkıyı )?(?:durdur|duraklat|dur)(?: lütfen)?", "pause"),
    (r"(?:müziğe |şarkıya )?devam(?: et| ettir)?(?: lütfen)?", "resume"),
    (r"(?:müziği|şarkıyı) (?:aç|başlat|devam ettir)(?: lütfen)?", "resume the music"),
    (r"(?:sonraki|diğer|öbür)(?: şarkı| şarkıya geç)?|(?:şarkıyı )?geç", "next"),
    (r"önceki(?: şarkı)?|geri al", "previous"),
    (r"sesi? (?:aç|artır|yükselt)", "louder"),
    (r"sesi? (?:kıs|azalt|düşür)", "quieter"),
]


def _turkish(s):
    """Map Turkish / mixed commands ("anarchy high çalır mısın", "sesi 40 yap", "durdur") to the English ones."""
    t = s.strip().strip(" .,!?")
    low = t.lower()
    for pat, eng in TR_RULES:
        if re.fullmatch(pat, low):
            return eng
    m = re.fullmatch(r"ses(?:i|ini)? (?:yüzde |%)?(\d{1,3})(?: yap| olsun)?", low)
    if m:
        return "volume " + m.group(1)
    if re.match(r"(?:[şs]u|bu|o)n(?:u|lar[ıi])\b|hangisi", low) and not re.match(r"[şs]unu [çc]al\W+\w", low):
        return s                                                     # "şunu çal": which one, the server sees on the screen
    m = re.fullmatch(r"(.+?)(?:['’]?(?:y?[ıiuü]|n[ıiuü]))? (?:çal|çalar mısın|çalır mısın|çalar misin|"
                     r"çalabilir misin|çalsana|aç bakalım çal|çal bakalım|çal lütfen|"
                     r"dinlet|dinletir misin)", t, re.I)
    if m:
        return "play " + m.group(1)
    m = re.fullmatch(r"(?:şunu |bana )?çal[:,]? (.+)", t, re.I)
    if m:
        return "play " + m.group(1)
    m = re.fullmatch(r"(.+?)(?:['’](?:y?[ıiuü]|n[ıiuü]))? (?:aç|açar mısın|açsana)", t, re.I)
    if m and not re.search(r"\bses", m.group(1), re.I):
        return "open " + m.group(1)
    return s


# "işlemi aç" was read as "open işlemi" and opened a YouTube video: words about trades belong to the server
TRADE_WORDS = re.compile(r"^\W*(?:trades?|[iİıI][sşSŞ]lem\w*)\b|\b(?:trades?|[iİıI][sşSŞ]lem|poz)\w*\W.*\b(?:a[cç]|gir|kapat)\w*\W*$"
                         r"|^\W*(?:please )?open\b.*\b(?:trades?|positions?|long|short)\W*$", re.I)      # "open the DOGE trade"


def handle(text):
    """Return a spoken reply if text is a local laptop command, otherwise None."""
    if TRADE_WORDS.search(text):
        return None
    mine = voice_id.command(text)
    if mine:
        return mine
    page = browser.command(text)
    if page:
        return page
    if browser.on_screen(text):                  # "open the second video": the server looks for it on the screen
        return None
    video = youtube.wants(text)
    if video:
        kind, what, full = video
        go = functools.partial(newest_video if kind == "newest" else youtube_play, what)
        return youtube.in_full_screen(go) if full else go()
    s = text.strip().strip(" .,!?")
    s = "play some music" if SOME_MUSIC.fullmatch(s) else _turkish(s)
    s = FIXMAP.get(s.lower(), s)
    s = re.sub(r"\s*%", " percent", s)
    # STT sometimes glues the verb to the next word with no space
    # ("OpenMetcan Bahar"); split it back so the open/play regexes still match.
    s = re.sub(r"^((?i:open|play|watch))(?=[A-Z])", r"\1 ", s)    # also "OpenMertcan" with a capital O
    w = s.lower()
    if " " not in w and len(w) >= 4 and w != "olur":           # "olur" (yes) was heard as "louder"
        # a word that was heard a little wrong; at 0.6 "usage" paused the music instead of going to the server, "result" started it
        best = difflib.get_close_matches(w, ["pause", "resume", "next", "previous", "louder", "quieter"], n=1, cutoff=0.78)
        if best:
            s = best[0]
    err = None
    for _ in range(3):
        try:
            return _handle(s, s.lower())
        except urllib.error.HTTPError as e:
            err = e
            break
        except urllib.error.URLError as e:
            err = e
            time.sleep(2)
        except Exception as e:
            err = e
            break
    print("local command error:", str(err)[:300], flush=True)
    return "Something went wrong with that command, sir."

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "auth":
        spotify_auth()
        print("Spotify connected.")
    elif len(sys.argv) > 1 and sys.argv[1] == "devices":
        for d in _spotify("GET", "/me/player/devices").get("devices", []):
            print(d.get("name"), "|", d.get("type"), "| active:", d.get("is_active"), "| volume:", d.get("volume_percent"))
        st = _spotify("GET", "/me/player") or {}
        print("playing:", st.get("is_playing"), "|", (st.get("item") or {}).get("name"), "|", (st.get("device") or {}).get("name"))
    else:
        print(handle(" ".join(sys.argv[1:])) or "(not a local command)")
