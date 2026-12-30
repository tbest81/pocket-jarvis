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
_NTH = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "last": 9, "one": 1, "two": 2,
        "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "ilk": 1, "birinci": 1, "ikinci": 2, "üçüncü": 3,
        "dördüncü": 4, "beşinci": 5, "altıncı": 6, "yedinci": 7, "sekizinci": 8, "son": 9}
_N = r"(?:(?P<n%d>\d)\.?(?:st|nd|rd|th)?|(?P<w%d>" + "|".join(_NTH) + "))"
_GO, _GEC = r"(?:go (?:back )?to |switch to |open |show )?(?:the |my )?", r"(?:(?:y[ei])? ?(?:ge[çc]|git|d[öo]n|a[çc]|g[öo]ster)\w*)?"
_LITTLE = r"(?: (?:just )?a (?:little|bit)(?: bit)?(?: more)?)"
SAID = [(name, re.compile(rx, re.I)) for name, rx in (
    ("new tab", r"(?:open )?(?:a |an )?(?:new|empty) tab|yeni (?:bir )?sekme(?: a[çc]\w*)?"),
    ("reopen", r"(?:re-?open|open|bring back|restore) (?:the |that |my )?(?:last )?closed tab(?: again)?|"
               r"re-?open (?:the |that )?(?:last )?tab|"
               r"(?:son )?(?:kapanan|kapatt[ıi][ğg][ıi]m) sekmeyi (?:geri )?(?:a[çc]|getir)\w*"),
    ("close tab", r"close (?:the |this |that |my |current )*tab|(?:bu |[şs]u )?sekmeyi kapat\w*"),
    ("next tab", _GO + r"next tab|(?:switch|change)(?: the)? tabs?|(?:bir )?(?:sonraki|di[ğg]er|[öo]b[üu]r|yandaki) sekme" + _GEC +
     r"|sekme(?:yi)? de[ğg]i[şs]tir\w*"),
    ("previous tab", _GO + r"previous tab|(?:bir )?[öo]nceki sekme" + _GEC),
    ("tab", _GO + _N % (1, 1) + r" tab|" + _GO + r"tab (?:number )?" + _N % (2, 2) + "|" + _N % (3, 3) + r" sekme" + _GEC),
    ("go back", r"go back|(?:bir )?geri (?:d[öo]n|git)\w*"),
    ("back", r"go back (?:a|one|to the (?:previous|last)) page|(?:the )?previous page|"
             r"(?:bir )?[öo]nceki sayfa(?:ya)?(?: d[öo]n\w*| git\w*)?"),
    ("forward", r"go forward|(?:bir )?ileri git\w*"),
    ("refresh", r"(?:refresh|reload)(?: the| this)?(?: page| tab)?|(?:sayfay[ıi] )?yenile\w*"),
    ("a little down", r"scroll(?: down)?" + _LITTLE + r"(?: down)?|bira?z a[şs]a[ğg][ıi](?:ya)?(?: in\w*| kay\w*)?|"
                      r"a[şs]a[ğg][ıi](?:ya)? bira?z (?:in|kay)\w*"),
    ("a little up", r"scroll up" + _LITTLE + r"|scroll" + _LITTLE + r" up|bira?z yukar[ıi](?:ya)?(?: [çc][ıi]k\w*| kay\w*)?|"
                    r"yukar[ıi](?:ya)? bira?z (?:[çc][ıi]k|kay)\w*"),
    ("bottom", r"(?:scroll|go)(?: down)?(?: all the way)?(?: down)? to the (?:bottom|end)(?: of the page)?|scroll all the way down|"
               r"(?:sayfan[ıi]n )?(?:en alta?|en alt[ıi]na|sonuna|sona) (?:in|git|kay)\w*"),
    ("top", r"(?:scroll|go)(?: back)?(?: up)?(?: all the way)?(?: up)? to the (?:top|beginning)(?: of the page)?|scroll all the way up|"
            r"(?:sayfan[ıi]n )?(?:en [üu]ste?|en [üu]st[üu]ne|en ba[şs]a|ba[şs][ıi]na) (?:[çc][ıi]k|git|d[öo]n|kay)\w*"),
    ("down", r"scroll(?: down)?(?: more| again| the page)?|page down|(?:sayfay[ıi] )?a[şs]a[ğg][ıi](?:ya)? (?:in|kay)\w*"),
    ("up", r"scroll up(?: more| again)?|page up|(?:sayfay[ıi] )?yukar[ıi](?:ya)? (?:[çc][ıi]k|kay)\w*"),
    ("zoom reset", r"(?:reset|normal)(?: the)? zoom|zoom (?:back )?to normal|normal boyut\w*(?: d[öo]n\w*| getir\w*)?"),
    ("zoom in", r"zoom in(?: more|" + _LITTLE + r")?|(?:sayfay[ıi] )?(?:yak[ıi]nla[şs]t[ıi]r|b[üu]y[üu]t)\w*"),
    ("zoom out", r"zoom out(?: more|" + _LITTLE + r")?|(?:sayfay[ıi] )?(?:uzakla[şs]t[ıi]r|k[üu][çc][üu]lt)\w*"),
    ("full screen", r"(?:go |go to |make (?:it|this|the (?:video|page)) |open (?:it |the video )?(?:in )?|exit |leave |close )?"
                    r"(?:the )?full ?-?screen(?: mode)?|(?:videoyu )?tam ekran(?: yap\w*| ol\w*)?|tam ekrandan [çc][ıi]k\w*"),
    ("pause video", r"(?:pause|stop)(?: playing)? (?:the |this |that )?(?:youtube )?video|(?:bu |[şs]u )?videoyu (?:durdur|duraklat)\w*"),
    ("resume video", r"(?:resume|continue|unpause)(?: playing)? (?:the |this |that )?(?:youtube )?video|"
                     r"(?:bu |[şs]u )?video(?:yu|ya) devam (?:et|ettir)\w*"),
    ("enter", r"(?:press|hit) (?:the )?enter(?: key)?|enter[' ]?(?:a|tu[şs]una)? bas\w*"),
    ("escape", r"(?:press|hit) (?:the )?esc(?:ape)?(?: key)?|esc[' ]?(?:ye|e|tu[şs]una)? bas\w*"),
    ("google", r"(?:google|search for|search|look for|look up) (?P<q1>.+?) (?:on|in|with) google|(?:search (?:on |in )?google for|"
               r"google for) (?P<q2>.+)|google'?da (?P<q3>.+?) ara(?:t\w*|r m[ıi]s[ıi]n)?|(?P<q4>.+?)(?:'[yn]?[ıiuü])? google'?da ara\w*"),
    ("site", r"(?:open|go to|visit) (?P<u1>[\w-]+(?:(?:\.| dot | nokta )[\w-]+)+(?:/\S*)?)|"
             r"(?P<u2>[\w-]+(?:(?:\.| dot | nokta )[\w-]+)+(?:/\S*)??)(?:'\w{1,3})? (?:a[çc]|gir)\w*"),
    ("again", r"(?:scroll )?(?:more|again)|once more|one more time|bir(?: kere)? daha|bi daha|bira?z daha"),
)]
# "write Travis Scott in the search bar" on these pages is done with the page's own address, at once and without looking for the box
SEARCHES = [(re.compile(rx, re.I), name, url) for rx, name, url in (
    (r"\byoutube\b", "YouTube", "https://www.youtube.com/results?search_query="), (r"\bamazon\b", "Amazon", "https://www.amazon.it/s?k="),
    (r"\bwikipedia\b", "Wikipedia", "https://en.wikipedia.org/w/index.php?search="), (r"\breddit\b", "Reddit", "https://www.reddit.com/search/?q="),
    (r"\bgithub\b", "GitHub", "https://github.com/search?q="), (r"(?:^|/ )X\b(?= - )|\btwitter\b", "X", "https://x.com/search?q="),
    (r"\bgoogle\b", "Google", "https://www.google.com/search?q="))]
_BOX = r"(?:the |this )?(?:youtube |google )?search (?:bar|box|field|area)"
IN_THE_BOX = re.compile(r"(?:type|write|enter|put|search(?: for)?) (?P<a>.+?) (?:in|into|on|to) " + _BOX +
                        r"(?: and (?:then )?(?:search|press enter|hit enter|enter|go)(?: it)?)?|"
                        r"arama (?:kutusuna|[çc]ubu[ğg]una|yerine|k[ıi]sm[ıi]na) (?P<b>.+?) yaz\w*(?: ve (?:ara|enter\S* bas)\w*)?", re.I)
SEARCH = re.compile(r"search(?: for)? (?P<a>.+)|(?P<b>.+?)(?:'[yn]?[ıiuü])? ara(?:t|r m[ıi]s[ıi]n)?", re.I)
A_QUESTION = re.compile(r"\b(?:news|latest|about|price|weather|who|what|why|how|when|web|internet\w*|haber\w*|fiyat\w*|hava|"
                        r"hakk[ıi]nda|kim|ne|bir?|ben[ia]|biz[ie]|onu|bunu|[şs]unu|annem\w*|babam\w*|karde[şs]\w*|numara\w*)\b", re.I)
FILES = re.compile(r"\.(?:pdf|docx?|xlsx?|pptx?|txt|csv|py|png|jpe?g|gif|mp[34]|zip|exe)$", re.I)
_BEFORE = re.compile(r"^(?:\W|\b(?:hey|ok|okay|now|and|then|please|jarvis|can you|could you|would you|l[üu]tfen|[şs]imdi|hadi|tamam|bana|"
                     r"kanka)\b)+", re.I)
_AFTER = re.compile(r"(?:[^\w/]|\b(?:please|jarvis|now|sir|for me|l[üu]tfen|kanka|m[ıi]s[ıi]n|bakal[ıi]m)\b)+$", re.I)
# "open the second video" means one on the screen: the server has to look for it (without this YouTube looked for a video of that name)
ON_SCREEN = re.compile(
    r"^open (?:the |that |this )?(?:(?:\d+(?:st|nd|rd|th)?|top|next|last|first|second|third|fourth|fifth|sixth|seventh|eighth) )?"
    r"(?:one|video|result|link|e?-?mail|message|picture|image|photo|post|item|product|article|comment|chat|file|slide|story)s?"
    r"(?=$| (?:on|in|from|at|with|about|called|named|by)\b)|"
    r"^(?:(?:en [üu]stteki|\d+\.?|ilk|birinci|ikinci|[üu][çc][üu]nc[üu]|d[öo]rd[üu]nc[üu]|be[şs]inci|alt[ıi]nc[ıi]|son|"
    r"s[ıi]radaki|[şs]u|bu)(?: [cç][ıi]kan)? )(?:video|sonu[çc]|link|mail|mesaj|resim|resm|foto|haber|g[öo]nderi|[üu]r[üu]n|"
    r"yaz[ıi]|sohbet|dosya|slayt|hikaye)\w* a[çc]\w*$",
    re.I)
NO_BROWSER = "I cannot find a browser window, sir."
_did, _one = ["", 0.0], threading.Lock()


def plain(text):
    return _AFTER.sub("", _BEFORE.sub("", text.replace("İ", "i").replace("’", "'").strip())).strip()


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
        if name == "tab":
            n = int(got.get("n") or _NTH[got["w"].lower()])
            desk.press((CTRL, 0x30 + n), 1)
            said = "The last tab." if n == 9 else "Tab %d." % n
        else:
            if name == "full screen" and re.search("youtube|twitch|vimeo|netflix", desk.about(win)[1], re.I):
                name = "video full screen"
            keys, times, said = DO[name]
            desk.press(keys, times)
    _did[:] = "" if name in ("tab", "enter") or name.endswith(" video") else name, 0.0 if name.endswith(" video") else time.time()
    return said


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
