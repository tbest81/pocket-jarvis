"""The newest video of a channel, asked from YouTube itself (YOUTUBE_API_KEY in laptop.env, the same as for "open youtube ...").

30 Dec: "find the newest video of ..." opened the one on top of the results. A search is sorted by relevance, and sorted by date it shows
whatever anybody has uploaded with that word in it. So the channel is looked for, and the newest of its own videos is taken."""
import json
import re
import urllib.error
import urllib.parse
import urllib.request

from common import setting

API = "https://www.googleapis.com/youtube/v3/"
SHORT = 75                     # seconds: anything shorter is a Short or a teaser
_PLAIN = str.maketrans("ıİöÖüÜçÇşŞğĞ", "iIoOuUcCsSgG")
_WHAT = r"(?:youtube )?(?:video(?:clip)?|clip|upload|vlog|episode)s?"
_NEW = r"(?:very )?(?:newest|latest|most recent|last)"
NEWEST = re.compile(
    r"\W*(?:(?:hey|ok|okay|please|jarvis|can you|could you)\W+)*(?:play|open|watch|put on|show|find)(?: me)? (?:"
    r"(?:the |a )?" + _NEW + " " + _WHAT + r" (?:of|by|from) (?P<a>.+?)|"
    r"(?P<b>(?!(?:the|a|my|this|that|his|her|their|some)\b).+?)(?:['’]s|(?<=s)['’])? " + _NEW + " " + _WHAT + r")"
    r"(?: on youtube)?(?:\W+(?:please|sir|jarvis))*\W*|"
    r"\W*(?:(?:hey|jarvis|kanka|l[üu]tfen|bana|youtube['’]?(?:da|dan|ta|tan))\W+)*(?P<c>.+?)(?:['’]?(?:n?[ıiuü]n))? (?:en son|en yeni|son) "
    r"(?:video|klip|klib|vlog|b[öo]l[üu]m)\w* (?:a[çc]|oynat|[çc]al|izle|koy|ba[şs]lat)\w*(?: m[ıi]s[ıi]n)?\W*", re.I)


def asked(text):
    """Whose newest video he wants to see, or None."""
    m = NEWEST.fullmatch(text)
    return m and (m.group("a") or m.group("b") or m.group("c")).strip()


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
