"""What he is doing on the laptop, for Jarvis (29 Dec: "he should know whether I study, look at the market or work on Jarvis").

Every 5 seconds: which program is in front, and for a browser or Claude what kind of page, judged here from the window title.
What leaves the laptop is a kind ("study"), a name ("YouTube") and the times, never a title: of a study page the words that made
it one ("lecture, chemistry"), an unknown page is just "a web page". Adult pages are not recorded at all. No keys, no pictures.
The server decides whether it wants to know (he can stop it with "takibi durdur"); until it says so nothing is looked at."""
import faulthandler
import re
import sys
import time

import echo
import voice_id
from common import log
from server_link import port_open, server_call

EVERY, SEND = 5, 60
IDLE = {"video": 45 * 60, "game": 20 * 60, "study": 10 * 60, "document": 10 * 60, "claude": 10 * 60}     # else 5 minutes
FILM, PAUSED = 180 * 60, 15 * 60       # a film needs no touch for so long while it is to be heard; one that is silent has been stopped
BROWSERS = ("brave", "chrome", "msedge", "firefox", "opera", "vivaldi")
BROWSER_NAME = re.compile(r"\s+[-\u2013\u2014]\s+(?:Brave|Google Chrome|Microsoft\W*Edge|Mozilla Firefox|Opera|Vivaldi)\b.*$", re.I)
UNREAD = re.compile(r"^\s*\(\d+\+?\)\s*")


def _rx(words):
    return re.compile(r"(?<!\w)(?:%s)(?!\w)" % words, re.I)


# in this order; the name is what the server gets
PAGES = [
    ("other", "mail or bank", _rx(r"gmail|outlook|proton ?mail|inbox|gelen kutusu|posta in arrivo|webmail|unicredit|\w*bank\w*|"
                                  r"banca|paypal|wise|revolut|passwords?|[şs]ifre\w*|bitwarden|1password")),
    ("chat", "WhatsApp", _rx("whatsapp")), ("chat", "Telegram", _rx("telegram")), ("chat", "Discord", _rx("discord")),
    ("chat", "Instagram", _rx("instagram")),
    ("trading", "BingX", _rx("bingx|[a-z0-9]+usdt|perpetual futures")), ("trading", "TradingView", _rx("tradingview")),
    ("trading", "a market page", _rx(r"binance|hyperliquid|coinglass|coingecko|coinmarketcap|crypto\w*|kripto\w*|bitcoin|btc|altcoins?|"
                                     r"borsa|bist|nasdaq|stocks?|trading|traders?")),
    ("jarvis", "Jarvis", _rx("jarvis")),
]
STUDY = (r"moodle|lectures?|slides?|exercises?|exams?|mid-?terms?|esam[ei]|s[ıi]nav\w*|"
         r"ders\w*|homework|[öo]dev\w*|chemistry|kimya|chimica|mathematic\w*|matemat\w*|calculus|analisi|t[üu]rev\w*|"
         r"derivatives?|integrals?|limits? (?:and|of|ve)|python")
AFTER = [
    ("jarvis", "code", _rx("github|gitlab|stack ?overflow|hetzner|elevenlabs|ai studio|healthchecks|openrouter")),
    ("claude", "Claude", _rx("claude|chatgpt|gemini|copilot|perplexity")),
    ("video", "YouTube", _rx("youtube")),
    ("video", "a film or series", _rx("netflix|prime video|disney\\+?|twitch|imdb|dizi\\w*|film\\w*")),
    ("social", "X", re.compile(r"\btwitter\b|(?:^|/ )X$", re.I)), ("social", "social media", _rx("reddit|tiktok|facebook|linkedin")),
    ("music", "Spotify", _rx("spotify")),
]
CODE = ("powershell", "pwsh", "windowsterminal", "wt", "cmd", "code", "pycharm64", "idle", "putty", "wsl")
GAMES = ("steam", "steamwebhelper", "minecraft", "javaw", "epicgameslauncher", "cs2", "valorant-win64-shipping", "leagueclientux",
         "robloxplayerbeta", "gta5")
PAPERS = {"acrobat": "a PDF", "acrord32": "a PDF", "sumatrapdf": "a PDF", "foxitpdfreader": "a PDF", "winword": "a document",
          "powerpnt": "slides", "excel": "a spreadsheet", "onenote": "notes", "notion": "notes", "obsidian": "notes"}
ADULT = re.compile(r"porn|xvideos|xnxx|xhamster|redtube|youporn|tube8|spankbang|onlyfans|chaturbate|stripchat|brazzers|hentai|rule ?34|"
                   r"\b(?:xxx|nsfw|sex|sexy|seks|nudes?|milf|erotic\w*|erotik\w*|camgirls?|escorts?)\b|(?<!\w)\+?18\+", re.I)
AWAY = ("lockapp", "logonui", "")
WEB = ("web", "a web page")
SHOWN = re.compile(r"youtube|lecture|video|panopto|zoom|teams|konu anlat|webinar", re.I)       # study that is watched, not read


def kind(program, title, words=()):
    """(kind, name) of what is in front, or None when it is not recorded (the lock screen, adult pages)."""
    p, t = program.lower().removesuffix(".exe"), UNREAD.sub("", title or "").strip()
    if p in AWAY or ADULT.search(t):
        return None
    if p.startswith("python") or p == "pythonw":
        return ("other", "the Jarvis window") if "jarvis" in t.lower() else _page(t, words) or ("jarvis", "code")
    if p in GAMES or t.startswith("Minecraft"):
        return "game", "Minecraft" if "minecraft" in t.lower() or p in ("javaw", "minecraft") else "a game"
    for name in ("WhatsApp", "Telegram", "Discord", "Spotify"):
        if p.startswith(name.lower()):
            return "music" if name == "Spotify" else "chat", name
    if p in ("vlc", "netflix"):
        return "video", "a film or series"
    if p in CODE:
        found = _page(t, words)
        return found if found and found[0] in ("study", "jarvis") else ("jarvis", "code")
    if p in PAPERS:
        found = _page(t, words)
        return found if found and found[0] == "study" else ("document", PAPERS[p])
    if p == "claude":
        chat = re.sub(r"\s*[-\u2013\u2014|]?\s*\bClaude\b\s*", " ", t).strip()
        found = chat and _page(chat, words)
        return found if found and found[0] in ("study", "jarvis", "trading") else ("claude", "Claude, a named chat" if chat else "Claude")
    if p in BROWSERS:
        page = BROWSER_NAME.sub("", t)
        return _page(page, words) or (("document", "a PDF") if page.lower().endswith(".pdf") else WEB)
    if p == "applicationframehost":                    # Store apps all have this name
        return _page(t, words) or ("other", "an app")
    return "other", "Windows" if p in ("explorer", "searchhost", "shellexperiencehost", "startmenuexperiencehost") else p[:30]


# on YouTube a word like "sınav" is in the title of every second funny video (31 Dec: five minutes of them counted as study)
SUBJECT = _rx(r"lectures?|moodle|chemistry|kimya|chimica|mathematic\w*|matemat\w*|calculus|analisi|t[üu]rev\w*|derivatives?|integrals?|"
              r"python (?:tutorial|lesson|course|ders\w*)|konu anlat[ıi]m\w*|[çc][öo]z[üu]ml[üu]")


def _page(title, words=()):
    for k, name, rx in PAGES:
        if rx.search(title):
            return k, name
    found = _rx(STUDY + "".join("|" + re.escape(w) for w in words)).findall(title)
    if found and re.search(r"\byoutube\b", title, re.I) and not SUBJECT.search(title) and not (words and _rx(
            "|".join(re.escape(w) for w in words)).search(title)):
        found = []
    if found:
        return "study", ", ".join(dict.fromkeys(w.lower() for w in found))[:60]      # the words, not the title
    for k, name, rx in AFTER:
        if rx.search(title):
            return k, name
    return None


# ---------------------------------------------------------------- Windows
_windows = []


def _open_windows():
    """The Windows functions, prepared once."""
    import ctypes
    from ctypes import wintypes as w
    user, kernel = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    user.GetForegroundWindow.restype = w.HWND
    user.InternalGetWindowText.argtypes = (w.HWND, w.LPWSTR, ctypes.c_int)      # unlike GetWindowText it never waits for the window
    user.GetWindowThreadProcessId.argtypes = (w.HWND, ctypes.POINTER(w.DWORD))
    kernel.OpenProcess.argtypes, kernel.OpenProcess.restype = (w.DWORD, w.BOOL, w.DWORD), w.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = (w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD))
    kernel.CloseHandle.argtypes = (w.HANDLE,)
    kernel.GetTickCount.restype = w.DWORD

    class LastInput(ctypes.Structure):
        _fields_ = [("size", w.UINT), ("time", w.DWORD)]
    user.GetLastInputInfo.argtypes = (ctypes.POINTER(LastInput),)
    return ctypes, w, user, kernel, LastInput


def about(hwnd):
    """(program, title) of a window."""
    if not _windows:
        _windows.extend(_open_windows())
    ctypes, w, user, kernel, _ = _windows
    text, pid, program = ctypes.create_unicode_buffer(400), w.DWORD(), ""
    user.InternalGetWindowText(hwnd, text, 400)
    user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    handle = kernel.OpenProcess(0x1000, False, pid.value)          # PROCESS_QUERY_LIMITED_INFORMATION
    if handle:
        path, size = ctypes.create_unicode_buffer(500), w.DWORD(500)
        if kernel.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
            program = path.value.replace("/", "\\").rsplit("\\", 1)[-1]
        kernel.CloseHandle(handle)
    return program or "unknown", text.value


def front():
    """(program, window title, seconds since the last key or mouse movement)."""
    if not _windows:
        _windows.extend(_open_windows())
    ctypes, w, user, kernel, LastInput = _windows
    last = LastInput(ctypes.sizeof(LastInput), 0)
    user.GetLastInputInfo(ctypes.byref(last))
    idle = ((kernel.GetTickCount() - last.time) & 0xFFFFFFFF) / 1000.0
    hwnd = user.GetForegroundWindow()
    return (*about(hwnd), idle) if hwnd else ("", "", idle)


# ---------------------------------------------------------------- times
class Watch:
    """Turns the looks into spans [start, end, kind, name]."""

    def __init__(self):
        self.done, self.now, self.seen, self.there = [], None, 0.0, 0.0
        self.words, self.title, self.titled, self.films = (), "", 0.0, set()

    def look(self, t, program, title, idle, sound=None):
        """idle: seconds since he last touched it. sound: does the laptop play something (None: nobody can tell)?"""
        found = self._film(t, kind(program, title, self.words), title, idle, sound)
        if self.now and t - self.seen > 60:            # the laptop slept
            self._close(self.now[1])
        self.seen, touched = t, t - idle
        watches = bool(found) and sound is not None and (found[0] == "video" or found[0] == "study" and bool(SHOWN.search(title)))
        self.there = max(self.there, t if watches and sound and idle < FILM else touched)          # the last sign that he is there
        if watches and sound and idle >= FILM:                   # three hours without a touch: he fell asleep over it
            self.there = touched + 45 * 60
        limit = PAUSED if watches else IDLE.get(found[0], 5 * 60) if found else 0
        if found and t - self.there > limit:
            if self.now:
                self._close(max(self.now[0], min(self.now[1], self.there)))
            return
        if self.now and (found is None or [*found] != self.now[2:]):
            self._close(t)
        if found and not self.now:
            self.now = [t, t, *found]
        elif found:
            self.now[1] = t

    def _film(self, t, found, title, idle, sound):
        """A page without a name that plays something while he sits there and touches nothing is a film, from its beginning on."""
        if found == WEB and sound and idle > 120:
            self.films = {*list(self.films)[-20:], title}
        if found == WEB and title in self.films:
            found = ("video", "a film or series")
            if self.now and self.now[2:] == [*WEB] and self.title == title:
                begun, end = max(self.now[0], self.titled), self.now[1]
                self._close(begun)
                self.now = [begun, end, *found]
        if title != self.title:
            self.title, self.titled = title, t
        return found

    def _close(self, end):
        self.now[1] = end
        if end - self.now[0] >= EVERY:
            self.done.append(self.now)
            if end - self.now[0] >= 30:
                log("activity: %d s %s (%s)" % (end - self.now[0], self.now[2], self.now[3]))
        self.now = None
        del self.done[:-2000]                          # the server may be away for a while, not for ever

    def spans(self):
        return self.done + ([self.now] if self.now and self.now[1] > self.now[0] else [])


_watch, BEGAN = [], time.time()


def farewell():
    """The last minute is told before the app goes: until 1 Jan up to sixty seconds of every sitting were lost."""
    try:
        if _watch and _watch[0].spans() and port_open():                 # without a line he must not wait for one
            server_call("/activity", {"spans": _watch[0].spans(), "hears": voice_id.who(), "since": BEGAN}, timeout=2)
    except Exception as e:
        log("activity: the last minute was not told:", repr(e)[:100])


def loop():
    if sys.platform == "win32":
        try:
            faulthandler.enable(sys.stderr)            # a crash inside a Windows function leaves its place in voice.log
        except Exception as e:
            log("activity: no crash trace:", str(e)[:80])
    watch, on, sent, failed, looked = Watch(), False, 0.0, 0, False
    _watch[:] = [watch]
    while True:
        try:
            t = time.time()
            if on:
                seen = front()
                if not looked:
                    looked = True
                    log("activity: first look:", kind(*seen[:2], watch.words) or "nothing recorded")
                watch.look(t, *seen, echo.playing())
            if t - sent >= SEND * min(5, 1 + failed):
                sent, n = t, len(watch.done)
                got = server_call("/activity", {"spans": watch.spans(), "hears": voice_id.who(), "since": BEGAN}, timeout=20)
                del watch.done[:n]
                failed = 0
                if bool(got.get("on")) != on:
                    on = bool(got.get("on"))
                    log("activity:", "watching" if on else "off")
                    watch = Watch()
                    _watch[:] = [watch]
                watch.words = tuple(got.get("words") or ())
        except Exception as e:
            failed += 1
            if failed in (1, 20):
                log("activity: failed", repr(e)[:150])
            if sys.platform != "win32":
                return
        time.sleep(EVERY)
