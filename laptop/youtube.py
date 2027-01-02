"""The newest video of a channel, asked from YouTube itself (YOUTUBE_API_KEY in laptop.env, the same as for "open youtube ...").

30 Dec: "find the newest video of ..." opened the one on top of the results. A search is sorted by relevance, and sorted by date it shows
whatever anybody has uploaded with that word in it. So the channel is looked for, and the newest of its own videos is taken."""
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import browser
from common import setting

API = "https://www.googleapis.com/youtube/v3/"
SHORT = 75                     # seconds: anything shorter is a Short or a teaser
_PLAIN = str.maketrans("ıİöÖüÜçÇşŞğĞ", "iIoOuUcCsSgG")
_WHAT = r"(?:youtube |music )?(?:video(?: ?clip)?|clip|upload|vlog|episode)s?"
_NEW = r"(?:very )?(?:newest|latest|most recent|last)"
_CALL = r"\W*(?:(?:hey|ok|okay|please|jarvis|can you|could you|now|kanka|l[üu]tfen|bana|[şs]imdi|hadi)\b\W*)*"
_THERE = r"(?:(?:go to|open) youtube\b\W*(?:(?:and|then)\b\W*)*)?"
_ORADA = r"(?:youtube['’]?\w{0,3} (?:gir|git|a[çc])\w*\W+(?:(?:ve|sonra)\b\W*)*|youtube['’]?(?:da|dan|ta|tan) )?"
_AC = r"(?:a[çc]|oynat|[çc]al|izle|koy|ba[şs]lat)\w*(?: m[ıi]s[ıi]n)?"
_THIS = (r"(?:the|a|my|this|that|his|her|their|some|it|first|second|third|fourth|fifth|next|last|top|same|other|new|whole|full|\d+|"
         r"bu|[şs]u|o|en|[üu]stteki|ilk|ikinci|[üu][çc][üu]nc[üu]|son|sonraki|[öo]nceki|di[ğg]er)\b")
_END = r"(?: on youtube)?(?:\W+(?:please|sir|jarvis|l[üu]tfen|kanka))*\W*"
NEWEST = re.compile(
    _CALL + _THERE + r"(?:play|open|watch|put on|show|find|look for)(?: me)? (?:"
    r"(?:the |a )?" + _NEW + " " + _WHAT + r" (?:of|by|from) (?P<a>.+?)|"
    r"(?P<b>(?!" + _THIS + r").+?)(?:['’]s|(?<=s)['’])?,? " + _NEW + " " + _WHAT + r")"
    r"(?:,? and (?:then )?(?:play|open|watch|start) it)?" + _END + "|" +
    _CALL + _THERE + r"(?:search|look) for (?P<d>.+?)\W+(?:(?:and|then)\b\W*)*(?:play|open|watch) (?:the |his |her |their )?" + _NEW + " " +
    _WHAT + _END + "|" +
    _CALL + _ORADA + r"(?P<c>.+?)(?:['’]?n?[ıiuü]n|(?:['’]y?[ıiuü])? ara\w*,?(?: ve)?)? (?:en son|en yeni|son) "
    r"(?:video|klip|klib|vlog|b[öo]l[üu]m)\w* " + _AC + _END, re.I)
FIRST = re.compile(
    _CALL + r"(?:(?:play|open|watch|put on) (?P<a>.+?) on youtube|"
    r"(?:open |go to )?youtube(?: and)? (?:play|watch|search for|open) (?P<b>.+?)|open youtube (?P<c>(?!and\b).+?)|"
    r"(?:play|watch|put on) (?:the )?(?P<d>(?!" + _THIS + r"|video\b).+?) (?:music )?(?:video(?: ?clip)?|clip))" + _END + "|" +
    _CALL + r"(?:youtube['’]?(?:da|dan|ta|tan) )?(?P<e>(?!" + _THIS + r").+?) (?:video|klip|klib)\w* " + _AC + _END, re.I)
_FULL = re.compile(
    r"[\s,]*(?:\b(?:and|then)\b[\s,]*)*"
    r"(?:\b(?:play|open|watch|put|make|show|turn|go|switch|view)\b(?: (?:it|that|this|the video))?\s*)?"
    r"(?:\b(?:on|in|to|into)\b(?: the| a)?\s*)?\bfull ?-?screen(?: mode)?\W*$|"
    r"[\s,]*(?:\b(?:ve|sonra)\b\s*)*(?:\b(?:onu|bunu)\b\s*)?\btam ekran(?:da)?(?: (?:yap|ol|a[çc]|oynat|[çc]al|izle)\w*)?\W*$",
    re.I)
# not the name of a video but something to do first, or one of those he sees
_MORE = re.compile(r"[,;]|\b(?:gir|git|ara|arat|bul|t[ıi]kla|search|find|open|click|go)\b|(?:^|\s)" + _THIS + "$", re.I)
# "play ... video", "... on full screen": never a song. ("Play Video Games" is one.)
NO_SONG = re.compile(r"^(?!video\b).+\b(?:video(?: ?clip)?|clip)\b|\bfull ?-?screen\b|\byoutube\b", re.I)


def asked(text):
    """Whose newest video he wants to see, or None."""
    m = NEWEST.fullmatch(text)
    return m and next(filter(None, m.groupdict().values())).strip(" ,")


def wants(text):
    """("newest" or "first", of whom or what, in full screen?) when he asks for a video on YouTube by its name, else None."""
    said, tries = text.strip(), [(text.strip(), False)]
    m = _FULL.search(said)
    if m:
        tries = [(said[:m.start()], True), (re.sub(r"\btam ekran(?:da)?\s+", "", said, flags=re.I), True)]
    for t, full in tries:
        if asked(t):
            return "newest", asked(t), full
        m = FIRST.fullmatch(t)
        what = m and next(filter(None, m.groupdict().values())).strip(" ,")
        what = what and re.sub(r"^youtube ?['’]?(?:da|de|dan|den)\s+", "", what, flags=re.I)        # "youtube da redox videosu aç"
        if what and not _MORE.search(what):
            return "first", what, full
    return None


def in_full_screen(open_it):
    """open_it() opens a video in the browser and says so; when its page is there, the video is made full screen."""
    desk = browser._desk()
    win = desk and browser._browser(desk)
    before, reply = desk.about(win)[1] if win else "", open_it()
    if not desk or not reply.startswith("Opening"):
        return reply
    threading.Thread(target=_press_f, args=(desk, before), daemon=True).start()
    return reply.rstrip(".") + ", in full screen."


def _press_f(desk, before):
    end = time.time() + 12
    while time.time() < end:
        time.sleep(0.4)
        win = browser._browser(desk)
        title = desk.about(win)[1] if win else ""
        if " - youtube" in title.lower() and (title != before or time.time() > end - 6):
            break
    else:
        return print("full screen: the video did not come", flush=True)
    for _ in range(3):                                     # the player takes the key only when it is ready
        time.sleep(1.5)
        with browser._one:
            if not desk.show(win):
                return None
            size = desk.share(win)
            desk.press((0x46,), 1)
        time.sleep(1.0)
        if desk.share(win) != size or size == 1.0:         # (1.0: the window was full screen already, so it cannot be seen)
            return None


def _get(what, **ask):
    key = setting("YOUTUBE_API_KEY")
    if not key:
        raise LookupError("My YouTube key is missing.")
    url = API + what + "?" + urllib.parse.urlencode(dict(ask, key=key))
    with urllib.request.urlopen(url, timeout=8) as r:
        return json.loads(r.read().decode("utf-8")).get("items") or []


def _name(title):
    """"UZI", "Uzi - Topic", "UziVEVO" and "Uzi Official" are the same name."""
    s = re.sub(r"vevo$|\b(?:official|resmi|topic|channel|kanal[ıi]?|tv|music|m[üu]zik)\b", "", title.translate(_PLAIN).lower())
    return re.sub(r"[\W_]+", "", s)


def channel(name):
    """The channel he means: of those with exactly that name the one with the most subscribers, else the first one YouTube finds."""
    ids = [i["id"]["channelId"] for i in _get("search", part="snippet", type="channel", q=name, maxResults=15)]
    if not ids:
        return None
    known = {c["id"]: c for c in _get("channels", part="snippet,statistics,contentDetails", id=",".join(ids), maxResults=50)}
    rows = [known[i] for i in ids if i in known]
    rows = [c for c in rows if not c["snippet"]["title"].endswith("- Topic")] or rows            # made by YouTube itself: only sound
    same = [c for c in rows if _name(c["snippet"]["title"]) == _name(name)]
    return max(same, key=lambda c: int(c.get("statistics", {}).get("subscriberCount") or 0)) if same else rows[0] if rows else None


def _seconds(duration):
    m = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", duration or "")
    return sum(int(n or 0) * s for n, s in zip(m.groups(), (86400, 3600, 60, 1))) if m else 0


def newest(name):
    """{"title", "url", "channel", "day"} of the newest video of that channel that can be watched now, or None. No Shorts."""
    c = channel(name)
    if not c:
        return None
    uploads = c["contentDetails"]["relatedPlaylists"]["uploads"]
    for playlist in ("UULF" + uploads[2:], uploads):           # the first holds no Shorts; YouTube does not document it, so it may go
        try:
            rows = _get("playlistItems", part="contentDetails", playlistId=playlist, maxResults=20)
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            continue
        ids = [i["contentDetails"]["videoId"] for i in rows]
        videos = _get("videos", part="snippet,contentDetails", id=",".join(ids)) if ids else []
        videos = [v for v in videos if v["snippet"].get("liveBroadcastContent", "none") == "none"]           # nothing that is still to come
        videos = [v for v in videos if _seconds(v["contentDetails"].get("duration")) > SHORT] or videos
        if videos:
            v = max(videos, key=lambda v: v["snippet"]["publishedAt"])
            return {"title": v["snippet"]["title"], "url": "https://www.youtube.com/watch?v=" + v["id"],
                    "channel": c["snippet"]["title"], "day": v["snippet"]["publishedAt"][:10]}
    return None
