"""His browser by voice, and the mouse and the keyboard for the server.

"next tab", "scroll down", "aşağı kaydır" are done at once with the browser's own keys. For "click on the second video" the server
looks at the screen (server/jarvis/skills/browser.py) and sends the point; here it is clicked, and what he dictates is typed. Nothing
is installed in the browser. Pages where money moves (MONEY) are neither clicked nor typed on: his trades are opened by the server's
own code only."""
import os
import re
import threading
import time
import urllib.parse
import webbrowser

import activity
from browser_words import AFTER, A_QUESTION, BEFORE, FILES, IN_THE_BOX, NTH, ON_SCREEN, SAID, SEARCH, SEARCHES
from desk import ALT, CTRL, SHIFT, TAB, desk as _desk

# by the title of the window; the first two are how an exchange names a page: "$153.17 | ANTUS ...", "BTCUSDT USDⓈ-M"
MONEY = re.compile(
    r"^\W*\$?[\d.,]+ ?\||usd[\u24c8\u24e2]|bingx|binance|bybit|\bokx\b|mexc|bitget|gate\.io|kucoin|hyperliquid|coinbase|kraken|"
    r"bitstamp|metamask|phantom|wallet|\w{2,}usdt\b|perpetual|\bfutures\b|tradingview|etoro|trading ?212|degiro|robinhood|midas|"
    r"unicredit|\w*bank\w*|banca|intesa|\bn26\b|paypal|\bwise\b|revolut|papara|klarna|check-?out|payments?\b|[öo]deme|"
    r"pagament\w*|\bcassa\b|1password|bitwarden|passwords?|[şs]ifre", re.I)
# what is done: (keys pressed together, how often), what he is told
DO = {
    "new tab": ((CTRL, 0x54), 1, "New tab."), "close tab": ((CTRL, 0x57), 1, "Tab closed."),
    "reopen": ((CTRL, SHIFT, 0x54), 1, "The closed tab is back."), "next tab": ((CTRL, TAB), 1, "Next tab."),
    "previous tab": ((CTRL, SHIFT, TAB), 1, "Previous tab."), "back": ((ALT, 0x25), 1, "Back."), "forward": ((ALT, 0x27), 1, "Forward."),
    "refresh": ((0x74,), 1, "Refreshed."), "down": ((0x22,), 1, "Down."), "up": ((0x21,), 1, "Up."),
    "a little down": ((0x28,), 6, "A little down."), "a little up": ((0x26,), 6, "A little up."),
    "bottom": ((0x23,), 1, "The end of the page."), "top": ((0x24,), 1, "The top of the page."),
    "zoom in": ((CTRL, 0x6B), 1, "Bigger."), "zoom out": ((CTRL, 0x6D), 1, "Smaller."), "zoom reset": ((CTRL, 0x30), 1, "Normal size."),
    "full screen": ((0x7A,), 1, "Full screen."), "video full screen": ((0x46,), 1, "Full screen."),
    "pause video": ((0x4B,), 1, "Paused."), "resume video": ((0x4B,), 1, "Playing."),
    "enter": ((0x0D,), 1, "Enter."), "escape": ((0x1B,), 1, "Escape."),
}
NO_BROWSER = "I cannot find a browser window, sir."
_did, _one = ["", 0.0], threading.Lock()


def plain(text):
    return AFTER.sub("", BEFORE.sub("", text.replace("İ", "i").replace("’", "'").strip())).strip()


def on_screen(text):
    return bool(ON_SCREEN.search(plain(text)))


def _meant(text):
    """(name of what he wants, the match), or (None, None)."""
    said = plain(text)
    for name, rx in SAID:
        m = rx.fullmatch(said)
        if m:
            return name, m
    return None, None


def knows(text):
    """Is it a short browser command, which is also taken without a new "hey jarvis" right after an answer?"""
    name = _meant(text)[0]
    return bool(name) and (name != "again" or _fresh())


def _fresh():
    return bool(_did[0]) and time.time() - _did[1] < 60


def command(text):
    """Does it when it is about the browser, and says what was done. None: it is something else."""
    name, m = _meant(text)
    if not name:
        return _search_here(plain(text))
    if name == "again" and not _fresh():
        return None
    got = {k[0]: v for k, v in m.groupdict().items() if v}
    if name == "google":
        return _open("https://www.google.com/search?q=" + urllib.parse.quote_plus(got["q"]), "Searching Google for " + got["q"] + ".")
    if name == "site":
        u = re.sub(r" (?:dot|nokta) ", ".", got["u"])
        return None if FILES.search(u) or not re.search(r"\.[a-z]{2,}(?:/|$)", u, re.I) else _open("https://" + u, "Opening " + u + ".")
    if name == "again":
        name = _did[0]
    desk = _desk()
    if desk is None:
        return None
    with _one:
        if name == "go back" and not _is_browser(desk, desk.front()):
            return None                                     # with no page in front it is the song, as before
        name = "back" if name == "go back" else name
        win = desk.front() if name in ("enter", "escape") else _browser(desk)
        if not win:
            return NO_BROWSER
        if name.endswith(" video") and "youtube" not in desk.about(win)[1].lower():
            return None                                     # another player: the server looks at it
        if name in ("enter", "escape"):
            if _mine(desk, win) and not (win := _behind(desk)):
                return NO_BROWSER
            if name == "enter" and MONEY.search(desk.about(win)[1]):
                return "I cannot press Enter where money moves, sir. That one is yours."
        if not desk.show(win):
            return "I could not bring the browser to the front, sir."
        if name == "leave full screen":
            said = _leave_full_screen(desk, win)
        elif name == "tab":
            n = int(got.get("n") or NTH[got["w"].lower()])
            desk.press((CTRL, 0x30 + n), 1)
            said = "The last tab." if n == 9 else "Tab %d." % n
        else:
            if name == "full screen" and re.search("youtube|twitch|vimeo|netflix", desk.about(win)[1], re.I):
                name = "video full screen"
            keys, times, said = DO[name]
            desk.press(keys, times)
    _did[:] = "" if name in ("tab", "enter") or name.endswith(" video") else name, 0.0 if name.endswith(" video") else time.time()
    return said


def _leave_full_screen(desk, win):
    """Escape for a video, F11 for the whole browser, and F where the player keeps the Escape for itself. (30 Dec: "get off full screen"
    was no command, and he was told that it was being done.)"""
    for key in (0x1B, 0x7A, 0x46):
        if key == 0x46 and "youtube" not in desk.about(win)[1].lower():
            break
        desk.press((key,), 1)
        time.sleep(0.7)
        if desk.share(win) != 1.0:                          # a full screen covers the screen exactly, a big window a little more or less
            return "Out of full screen."
    return "I could not get out of full screen, sir."


def _search_here(said):
    """"Search for Travis Scott" with YouTube in front, and "write ... in the search bar" on any page of SEARCHES; else None."""
    box = IN_THE_BOX.fullmatch(said)
    m = box or SEARCH.fullmatch(said)
    desk = _desk() if m else None
    win = desk and (_behind(desk) if _mine(desk, desk.front()) else desk.front())
    if not win or not _is_browser(desk, win):
        return None
    q, title = (m.group("a") or m.group("b")).strip(), desk.about(win)[1]
    found = next(((name, url) for rx, name, url in SEARCHES if rx.search(title)), None)
    if not found or not box and (found[0] != "YouTube" or A_QUESTION.search(q) or len(q.split()) > 6):
        return None
    with _one:
        if not desk.show(win):
            return "I could not bring the browser to the front, sir."
        desk.press((CTRL, 0x4C), 1)                           # the address bar, so it stays in the same tab
        time.sleep(0.15)
        desk.write(found[1] + urllib.parse.quote_plus(q))
        desk.press((0x0D,), 1)
    _did[:] = "", time.time()
    return "Searching %s for %s." % (found[0], q)


def goes_on(reply):
    """After "scroll down" he may say "more" without calling again."""
    return bool(reply) and time.time() - _did[1] < 5 and reply != NO_BROWSER


def _open(url, said):
    webbrowser.open(url)
    return said


# ---------------------------------------------------------------- for the server
def money_in_front():
    """Is the page he looks at one where nothing is clicked? Then nobody has to look for the button first (30 Dec: he was asked "shall I
    really click Open Short?", and a yes would have been refused)."""
    desk = _desk()
    win = desk and (_behind(desk) if _mine(desk, desk.front()) else desk.front())
    return bool(win) and bool(MONEY.search(desk.about(win)[1]))


def video_in_front():
    """Does he look at a YouTube page?"""
    desk = _desk()
    win = desk and (_behind(desk) if _mine(desk, desk.front()) else desk.front())
    return bool(win) and _is_browser(desk, win) and " - youtube" in desk.about(win)[1].lower()


def click(x, y, only_browser=False):
    """Clicks a point of the main screen; x and y from 0 to 1. {"title": whose window it was} or {"error": "money" / "no window"}."""
    desk = _desk()
    if desk is None or not (0 <= x <= 1 and 0 <= y <= 1):
        return {"error": "no such point"}
    with _one:
        wide, high = desk.size()
        px, py = min(int(x * wide), wide - 1), min(int(y * high), high - 1)
        hidden = []
        for _ in range(4):                                  # the picture was taken without the Jarvis windows: out of the way with them
            win = desk.at(px, py)
            if not win or not _mine(desk, win):
                break
            big = desk.share(win) > 0.3
            desk.away(win, big)
            if not big:
                hidden.append(win)
        else:
            win = None
        try:
            if not win:
                return {"error": "no window there"}
            title = desk.about(win)[1]
            if MONEY.search(title):
                return {"error": "money"}
            if only_browser and not _is_browser(desk, win):
                return {"error": "that point is not in the browser"}
            desk.click(px, py)
            return {"title": title[:80]}
        finally:
            for w in hidden:
                desk.back(w)


def write(text, enter=False, only_browser=False):
    """Types text where the cursor is, and presses Enter only when asked. {"title": ...} or {"error": ...} as click()."""
    desk = _desk()
    if desk is None or not text:
        return {"error": "nothing to type"}
    with _one:
        win = desk.front()
        if (not win or _mine(desk, win)) and not (win := _behind(desk)):
            return {"error": "no window there"}
        title = desk.about(win)[1]
        if MONEY.search(title):
            return {"error": "money"}
        if only_browser and not _is_browser(desk, win):
            return {"error": "the browser is not in front"}
        if not desk.show(win):
            return {"error": "I could not bring that window to the front"}
        desk.write(re.sub(r"[\r\n\t]+", " ", str(text))[:2000])          # in a chat a new line would send it
        if enter:
            time.sleep(0.15)
            desk.press((0x0D,), 1)
        return {"title": title[:80]}


# ---------------------------------------------------------------- windows
def _is_browser(desk, win):
    return bool(win) and desk.about(win)[0].lower().removesuffix(".exe") in activity.BROWSERS


def _mine(desk, win):
    return desk.pid(win) == os.getpid()


def _browser(desk):
    """The browser window he used last: the first one from the front, one that is minimised only when there is no other."""
    found = [w for w in desk.windows() if _is_browser(desk, w) and desk.about(w)[1]]
    return next((w for w in found if not desk.small(w)), found[0] if found else None)


def _behind(desk):
    """What lies behind the Jarvis window."""
    return next((w for w in desk.windows() if not _mine(desk, w) and not desk.small(w) and desk.about(w)[1]
                 and desk.about(w)[1] != "Program Manager"), None)
