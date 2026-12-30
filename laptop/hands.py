"""A job in his browser that Jarvis does by himself. The server decides every step from a picture of the page
(server/jarvis/skills/errand.py); here it is done, and the next picture is taken when the page stands still again.

  POST /step {"job", "do", "note"} -> {"jpg_b64", "title"}, {"title": ""} when no browser is in front, or {"error": why nothing was done}
     do: {"open": address} | {"newest": channel} | {"click": [x, y]} | {"type": text, "at": [x, y], "clear", "enter"} |
         {"key": a name in browser.DO} | {"wait": true} | {} = only look;  "end": true instead of do: the job is over
     "told" in the answer: what the step has found out

Only the browser is touched, and nothing on pages where money moves (browser.MONEY). "Stop" ends a job here at once, without the server.
While he moves the mouse nothing is done; when he goes on moving it, the job ends: two hands on one mouse are one too many."""
import base64
import re
import time
import urllib.parse
import webbrowser

import browser
import youtube
from common import bubble, log
from desk import CTRL

PATIENCE = 6.0                 # seconds to wait until he lets go of the mouse
ALIVE = 40.0                   # a job that has not asked for a step for so long is over (the server was restarted)
_job = {"id": "", "t": 0.0, "stopped": "", "mouse": None, "opened": False}
STOP = re.compile(r"\W*(?:(?:hey|ok|okay|please|no|jarvis|tamam|hay[ıi]r|l[üu]tfen|kanka)\W+)*"
                  r"(?:stop|cancel|abort|enough|never ?mind|leave it|dur|durdur|iptal(?: et)?|b[ıi]rak|yeter|vazge[çc]|bo[şs] ?ver)"
                  r"(?:\W+(?:it|that|this|the job|what you are doing|please|sir|jarvis|art[ıi]k|i[şs]i|onu|l[üu]tfen|kanka))*\W*", re.I)
# seconds after each step: (the least, how long the title may take to change, how long a new page needs after that before it shows
# anything, how long it may take to stand still). 30 Dec: a half-loaded page was looked at, and the next click went to its tab.
CALM = {"open": (1.0, 4.0, 1.3, 4.0), "click": (0.6, 1.2, 0.9, 2.5), "enter": (0.8, 3.0, 1.0, 3.0), "type": (0.4, 0.0, 0.0, 0.6),
        "key": (0.4, 0.0, 0.0, 1.2), "wait": (2.0, 0.0, 0.0, 3.0), "": (0.0, 0.0, 0.0, 0.0)}


# ---------------------------------------------------------------- his word
def running():
    return bool(_job["id"]) and _job["id"] != _job["stopped"] and time.time() - _job["t"] < ALIVE


def command(text):
    """"Stop" while a job runs. None: it is something else."""
    if not running() or not STOP.fullmatch(text.strip()):
        return None
    _job["stopped"] = _job["id"]
    log("job stopped by him")
    return "Stopped, sir."


_VERB = (r"(?:open|go|visit|search|look|find|click|press|type|write|scroll|select|choose|pick|read|tell|show|compare|check|"
         r"put|add|make|close|start|play|watch|give|like|"
         r"turn|skip|subscribe|pause|mute|share|send|buy|order|sort|filter|download|copy)\b")
_FIL = r"(?:(?:hey|ok|okay|now|also|please|jarvis|can you|could you|would you|just|i want you to|you|me|it)\b\W*)*"
_FIIL = re.compile(r"^(?:a[çc]|gir|git|ara|bul|t[ıi]kla|bas|yaz|oku|s[öo]yle|g[öo]ster|oynat|izle|[çc]al|se[çc]|kayd[ıi]r|bak|kapat|yap|"
                   r"kar[şs][ıi]la[şs]t[ıi]r|ba[şs]lat)(?:[ıiuü]p|t|sana|sene|[ıi]n[ıi]z|ar|er|[ıi]r)?$", re.I)
_LAST = re.compile(r"\W+(?:and |ve )(?:then |sonra )?(?:(?:press |hit )?(?:enter|search|go|send)(?: it)?|ara\w*|enter\S* bas\w*|"
                   r"g[öo]nder\w*)\W*$", re.I)
# these two were always done here at once: "open youtube and play ...", "open spotify and play ..."
_ONE = re.compile(r"\W*(?:(?:open |go to )?youtube(?: and)? (?:play|watch|search for|open) .+|.*\bspotify\b.*)", re.I | re.S)


def several(text):
    """Does he ask for more than one step ("go to YouTube, find ... and open the second one")? Then the server does the whole of it;
    "open (.+)" would have looked for a video of that name."""
    text = _LAST.sub("", text)
    parts = [p for p in re.split(r"\s*[,;.!?]\s*|\s+(?:and then|then|and|ve|sonra|sonra da)\s+", text) if p.strip()]
    steps = [bool(re.match(r"\W*" + _FIL + _VERB, p, re.I)) for p in parts]
    first = re.match(r"\W*" + _FIL + r"(?:play|watch|put on)\b(?P<it>.*)", text, re.I | re.S)      # "play Search and Destroy" is one song
    first = first and not youtube.NO_SONG.search(first.group("it").strip())
    if sum(steps) > 1 and not first:
        return sum(steps) > 2 or not _ONE.fullmatch(text)
    return sum(bool(_FIIL.match(w)) for w in re.findall(r"\w+", text)) > 1 and not _ONE.fullmatch(text)


def here(lc, text):
    """What local_commands does on this laptop at once, or None: then the server answers. Several steps are always the server's."""
    return command(text) or (lc.handle(text) if lc and (youtube.wants(text) or not several(text)) else None)


# ---------------------------------------------------------------- one step
def step(req, shot):
    """shot(without_me) -> JPEG of the screen."""
    desk, job = browser._desk(), str(req.get("job") or "")
    for line in req.get("log") or []:                        # what the server thinks about it: so voice.log tells the whole job
        log("job:   |", str(line)[:400])
    if req.get("end"):
        if _job["id"] == job:
            _job["id"] = ""
        return {}
    if desk is None or not job:
        return {"error": "there are no windows here"}
    if _job["id"] != job:
        _job.update(id=job, mouse=None, opened=False)
        win = desk.front()
        if win and browser._mine(desk, win) and desk.share(win) > 0.3:
            desk.away(win, True)                             # he wants to see it being done
    _job["t"] = time.time()
    do, note = req.get("do") or {}, str(req.get("note") or "")
    kind = next((k for k in ("open", "newest", "click", "type", "key", "wait") if k in do), "")
    moved = _his_hands(desk) if kind not in ("", "wait") else ""
    if _job["stopped"] == job:                              # before this step, or while the mouse was waited for
        return {"error": "stopped"}
    if moved == "goes on":
        return {"error": "his hands"}
    if moved and kind not in ("open", "newest"):
        return dict(_look(desk, shot, ""), failed="he moved the mouse meanwhile, so look again")
    if note:
        bubble(note, 4.0)
        log("job:", note)
    before, told = _title(desk), ""
    if kind == "newest":
        told, address = _newest(str(do["newest"]))
        kind, do = "open", {"open": address}
        if not address:
            return {"error": told}
    wrong = _do(desk, kind, do)
    _job["mouse"], _job["t"] = desk.cursor(), time.time()
    look = {"error": wrong} if wrong else _look(desk, shot, "enter" if do.get("enter") else kind, before)
    log("job: ->", look.get("error") or look.get("title") or "no browser in front")
    return dict(look, told=told) if told and "error" not in look else look


def _newest(name):
    """(what was found, its address), or (why not, "")."""
    try:
        got = youtube.newest(name)
    except Exception as e:
        log("YouTube did not say which is the newest:", type(e).__name__, getattr(e, "code", ""))      # (its text holds the key)
        return "YouTube did not answer", ""
    if not got:
        return "no channel of that name was found", ""
    return "opened the newest video of the channel %s: “%s”, of %s" % (got["channel"], got["title"], got["day"]), got["url"]


def _his_hands(desk):
    """"" when the mouse is where it was left, "moved" when he used it and let go, "goes on" when he does not let go."""
    left, now = _job["mouse"], desk.cursor()
    if left is None or left == now:
        return ""
    end = time.time() + PATIENCE
    while time.time() < end:
        time.sleep(0.5)
        last, now = now, desk.cursor()
        if last == now:
            _job["mouse"] = now
            return "moved"
    return "goes on"


def _in_front(desk):
    """The window he looks at, without the ones of Jarvis; None when it is no browser."""
    win = desk.front()
    if not win or browser._mine(desk, win):
        win = browser._behind(desk)
    return win if win and browser._is_browser(desk, win) else None


def _title(desk):
    win = _in_front(desk)
    return desk.about(win)[1] if win else ""


def _do(desk, kind, do):
    """Does it; "" or what went wrong."""
    if kind in ("", "wait"):
        return ""
    if kind == "open":
        return _open(desk, str(do["open"]))
    win = _in_front(desk)
    if not win:
        return "the browser is not in front"
    if browser.MONEY.search(desk.about(win)[1]):
        return "money"
    if kind == "key":
        with browser._one:
            if not desk.show(win):
                return "the browser did not come to the front"
            name = do["key"]
            if name == "full screen" and re.search("youtube|twitch|vimeo|netflix", desk.about(win)[1], re.I):
                name = "video full screen"
            keys, times, _ = browser.DO[name]
            desk.press(keys, times)
        return ""
    at = do.get("click") or do.get("at")
    if at:
        got = browser.click(float(at[0]), float(at[1]), only_browser=True)
        if got.get("error"):
            return got["error"]
    if kind == "type":
        time.sleep(0.4)
        if do.get("clear"):                                  # an old search is replaced; in any other field nothing of his is touched
            desk.press((CTRL, 0x41), 1)
        got = browser.write(do["type"], bool(do.get("enter")), only_browser=True)
        return got.get("error", "")
    return ""


def _open(desk, url):
    if not re.match(r"https?://[\w-]+\.", url) or browser.MONEY.search(urllib.parse.urlsplit(url).netloc.replace(".", " ")):
        return "money" if url.startswith("http") else "that is no address"
    win = _in_front(desk)
    if _job["opened"] and win:                               # the first page gets a tab of its own, the next ones the same tab
        with browser._one:
            if desk.show(win):
                desk.press((CTRL, 0x4C), 1)
                time.sleep(0.15)
                desk.write(url)
                desk.press((0x0D,), 1)
                return ""
    webbrowser.open(url)
    _job["opened"] = True
    for _ in range(24):                                      # a browser that was closed needs some seconds
        time.sleep(0.25)
        if _in_front(desk):
            return ""
    win = browser._browser(desk)
    return "" if win and desk.show(win) else "the browser did not come to the front"


def _look(desk, shot, kind, before=""):
    """The page when it stands still: its picture and title."""
    least, change, after, most = CALM[kind]
    time.sleep(least)
    end = time.time() + change
    while time.time() < end and _title(desk) == before:
        time.sleep(0.2)
    if _title(desk) != before:
        time.sleep(after)
    if _job["stopped"] == _job["id"]:
        return {"error": "stopped"}
    win = _in_front(desk)
    if not win and (kind or _job["opened"]):                 # something else came to the front (30 Dec: and it went on without a picture)
        win = browser._browser(desk)
        win = win if win and desk.show(win) else None
    if not win:
        return {"title": ""}
    if browser.MONEY.search(desk.about(win)[1]):
        return {"error": "money"}
    picture, end = shot(True), time.time() + most
    while time.time() < end:                                 # two pictures of nearly the same size: nothing moves any more
        time.sleep(0.3)
        last, picture = picture, shot(True)
        if abs(len(last) - len(picture)) < 0.004 * len(picture):
            break
    title = _title(desk)
    if browser.MONEY.search(title):                          # it has become one while the picture was taken
        return {"error": "money"}
    return {"jpg_b64": base64.b64encode(picture).decode("ascii"), "title": title[:80]}
