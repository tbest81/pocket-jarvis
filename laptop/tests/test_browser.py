"""The browser by voice: which words mean what, which window gets the keys, and where nothing is clicked or typed at all."""
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.modules.setdefault("sounddevice", types.ModuleType("sounddevice"))

import browser  # noqa: E402

ME, WEB, OLD, CHAT, SHOP, ORB = 1, 2, 3, 4, 5, 6


class Desk:
    """Windows from the front to the back; .did is what was pressed, typed and clicked, and where."""

    def __init__(self, *order):
        self.order, self.did, self.minimised, self.stubborn = list(order), [], set(), False
        self.titles = {ME: ("pythonw.exe", "Jarvis"), WEB: ("brave.exe", "Lo-fi beats - YouTube - Brave"),
                       OLD: ("chrome.exe", "News - Google Chrome"), CHAT: ("Telegram.exe", "Telegram"),
                       SHOP: ("brave.exe", "$48,844.7 | BTCUSDT Perpetual - Brave"), ORB: ("pythonw.exe", "")}

    about = lambda self, w: self.titles[w]                                                                # noqa: E731
    pid = lambda self, w: os.getpid() if w in (ME, ORB) else 99                                           # noqa: E731
    small = lambda self, w: w in self.minimised                                                           # noqa: E731
    windows = lambda self: list(self.order)                                                               # noqa: E731
    size = lambda self: (1000, 500)                                                                       # noqa: E731
    share = lambda self, w: 0.01 if w == ORB else 1.0                                                     # noqa: E731
    at = front = lambda self, *a: next((w for w in self.order if w not in self.minimised), None)          # noqa: E731

    def show(self, w):
        if self.stubborn:
            return False
        self.minimised.discard(w)
        self.order.sort(key=lambda x: x != w)
        return True

    def away(self, w, big):
        self.minimised.add(w)
        self.did.append(("away", w))

    def back(self, w):
        self.minimised.discard(w)
        self.did.append(("back", w))

    def press(self, keys, times):
        self.did.append((self.front(), keys, times))

    def write(self, text):
        self.did.append((self.front(), text))

    def click(self, x, y):
        self.did.append((self.front(), "click", x, y))


@pytest.fixture
def desk(monkeypatch):
    def put(*order):
        d = Desk(*order)
        monkeypatch.setattr(browser, "_desk", lambda: d)
        monkeypatch.setattr(browser, "_did", ["", 0.0])
        monkeypatch.setattr(browser.time, "sleep", lambda s: None)
        d.opened = []
        monkeypatch.setattr(browser.webbrowser, "open", d.opened.append)
        return d
    return put


WORDS = {
    "new tab": "open a new tab|Yeni sekme aç", "close tab": "close this tab|Close tab.|sekmeyi kapat|bu sekmeyi kapatır mısın",
    "reopen": "reopen the closed tab|kapanan sekmeyi geri aç", "next tab": "next tab|switch tab|sonraki sekmeye geç|diğer sekme",
    "previous tab": "go back to the previous tab|önceki sekmeye dön", "tab": "third tab|tab 4|ikinci sekmeye geç|son sekmeye git",
    "go back": "go back|geri dön", "back": "go back a page|önceki sayfaya dön", "forward": "go forward|ileri git",
    "refresh": "refresh the page|sayfayı yenile", "a little down": "scroll down a little|biraz aşağı kaydır",
    "a little up": "scroll up a bit|biraz yukarı çık", "bottom": "scroll to the bottom|en alta in", "top": "go back to the top|en üste çık",
    "down": "scroll down|Can you scroll down, please?|aşağı kaydır|aşağı in", "up": "scroll up|yukarı kaydır",
    "zoom in": "zoom in|sayfayı büyüt", "zoom out": "zoom out|uzaklaştır", "zoom reset": "reset zoom|normal boyuta dön",
    "full screen": "make it full screen|full screen|tam ekran yap",
    "leave full screen": "get off full screen|get off in full screen.|get out of the full screen|exit full screen|turn off full screen|"
                         "turn full screen off|close full screen|make it normal size|tam ekrandan çık|tam ekranı kapat",
    "enter": "press enter|enter'a bas", "escape": "press escape",
    "google": "search bitcoin on google|google'da hava durumu ara", "site": "open wikipedia.org|youtube.com'u aç", "again": "more|bir daha"}


@pytest.mark.parametrize("name, said", [(n, t) for n, ts in WORDS.items() for t in ts.split("|")])
def test_what_he_means(name, said):
    assert browser._meant(said)[0] == name


@pytest.mark.parametrize("said", (
    "what are my trades|next|pause|open youtube|trade durum|close the doge trade|what's on my screen|okay great|tell me more about it|"
    "müziği durdur|sesi kıs|geri al|go back to sleep|kapat|işlemleri yenile|devam et|close doc|google|open google|more or less|"
    "en son ne dedin|hesabı büyüt|wake up|scroll of truth").split("|"))
def test_what_is_something_else(said, desk):
    d = desk(WEB)
    assert browser._meant(said)[0] is None and browser.command(said) is None and not d.did and not d.opened


def test_the_browser_gets_the_keys_not_the_window_in_front(desk):
    d = desk(ME, CHAT, WEB, OLD)
    assert browser.command("scroll down") == "Down." and d.did == [(WEB, (0x22,), 1)] and browser.goes_on("Down.")
    assert browser.command("more") == "Down."
    assert browser.command("third tab") == "Tab 3." and browser.command("son sekme") == "The last tab."
    assert d.did[1:] == [(WEB, (0x22,), 1), (WEB, (0x11, 0x33), 1), (WEB, (0x11, 0x39), 1)]
    assert browser.command("more") is None                                       # "more" of what? no longer clear
    d = desk(ME, OLD, WEB)
    d.minimised.add(OLD)                                                         # a minimised one only when there is no other
    assert browser.command("close tab") == "Tab closed." and d.did == [(WEB, (0x11, 0x57), 1)]
    d = desk(ME, OLD)
    d.minimised.add(OLD)
    assert browser.command("next tab") == "Next tab." and d.did == [(OLD, (0x11, 9), 1)]


def test_go_back_is_the_page_only_when_a_page_is_in_front(desk):
    d = desk(WEB)
    assert browser.command("go back") == "Back." and d.did == [(WEB, (0x12, 0x25), 1)]
    d = desk(ME, WEB)
    assert browser.command("go back") is None and browser.command("go back a page") == "Back." and d.did == [(WEB, (0x12, 0x25), 1)]


def test_a_video_has_its_own_full_screen(desk):
    d = desk(WEB)
    browser.command("full screen")
    d.titles[WEB] = ("brave.exe", "News - Brave")
    browser.command("full screen")
    assert [k for _, k, _ in d.did] == [(0x46,), (0x7A,)]


def test_when_it_cannot_be_done_he_hears_so(desk):
    from speech_text import _local_failed
    desk(ME, CHAT)
    assert _local_failed(browser.command("next tab")) and not browser.goes_on(browser.command("next tab"))
    d = desk(CHAT, WEB)
    d.stubborn = True
    assert _local_failed(browser.command("next tab")) and not d.did


def test_searching_and_opening_a_site(desk):
    d = desk()
    assert browser.command("search the best phones on google") and browser.command("open wikipedia dot org")
    assert browser.command("youtube.com'u aç")
    assert d.opened == ["https://www.google.com/search?q=the+best+phones", "https://wikipedia.org", "https://youtube.com"]
    assert browser.command("open notes.pdf") is None and len(d.opened) == 3


@pytest.mark.parametrize("title, said, url", [
    ("Lo-fi - YouTube - Brave", "Search for Mertcan Bahar.", "https://www.youtube.com/results?search_query=Mertcan+Bahar"),
    ("YouTube - Brave", "write Travis Scott in the search bar", "https://www.youtube.com/results?search_query=Travis+Scott"),
    ("YouTube - Brave", "uzi ara", "https://www.youtube.com/results?search_query=uzi"),
    ("cats - Google Search - Brave", "type dogs in the search box and search", "https://www.google.com/search?q=dogs"),
    ("Amazon.it - Brave", "arama kutusuna usb kablo yaz ve ara", "https://www.amazon.it/s?k=usb+kablo"),
    ("cats - Google Search - Brave", "search for dogs", None), ("YouTube - Brave", "search the latest news about cars", None),
    ("YouTube - Brave", "beni ara", None), ("YouTube - Brave", "annemi ara", None),
    ("My notes - Brave", "write hello in the search bar", None), ("YouTube - Brave", "write a note", None),
    ("$1.20 | XUSDT YouTube - Brave", "what is this", None)])
def test_a_search_on_the_page_he_has_open_is_done_at_once(desk, title, said, url):
    """30 Dec: "Search for ..." with YouTube open went over the server and took 11 seconds."""
    d = desk(ME, WEB, OLD)
    d.titles[WEB] = ("brave.exe", title)
    reply = browser.command(said)
    if url is None:
        assert reply is None and not d.did
    else:
        assert reply.startswith("Searching ") and d.did == [(WEB, (0x11, 0x4C), 1), (WEB, url), (WEB, (0x0D,), 1)] and not d.opened


def test_only_the_window_in_front_counts_for_a_search(desk):
    d = desk(CHAT, WEB)
    assert browser.command("search for cats") is None and not d.did
    d = desk(ME, CHAT, WEB)
    d.titles[CHAT] = ("explorer.exe", "YouTube")                    # a folder of that name
    assert browser.command("search for cats") is None and not d.did


def test_the_page_with_money_is_known_before_anything_is_looked_for(desk):
    desk(ME, SHOP, WEB)
    assert browser.money_in_front()
    desk(ME, WEB, SHOP)
    assert not browser.money_in_front()
    desk(ME)
    assert not browser.money_in_front()


@pytest.mark.parametrize("said, reply", [
    ("pause the video", "Paused."), ("Videoyu durdur.", "Paused."), ("continue the video", "Playing."), ("videoya devam et", "Playing.")])
def test_the_video_is_paused_with_its_own_key(desk, said, reply):
    """30 Dec: "pause the video" went to the server and took four seconds."""
    d = desk(ME, WEB, OLD)
    assert browser.command(said) == reply and d.did == [(WEB, (0x4B,), 1)] and not browser.goes_on(reply)      # a film is not his words
    d = desk(OLD)
    assert browser.command(said) is None and not d.did


@pytest.mark.parametrize("after, keys, reply", [
    ([0.98], [0x1B], "Out of full screen."), ([1.0, 0.98], [0x1B, 0x7A], "Out of full screen."),
    ([1.0, 1.0, 1.02], [0x1B, 0x7A, 0x46], "Out of full screen."),
    ([1.0] * 3, [0x1B, 0x7A, 0x46], "I could not get out of full screen, sir.")])
def test_out_of_full_screen(desk, after, keys, reply):
    """30 Dec: "get off full screen" was no command here, and nothing happened."""
    d = desk(ME, WEB)
    d.share = lambda w: after.pop(0)
    assert browser.command("get off full screen") == reply and d.did == [(WEB, (k,), 1) for k in keys]


def test_does_he_look_at_a_video(desk):
    desk(ME, WEB, OLD)
    assert browser.video_in_front()
    desk(OLD, WEB)
    assert not browser.video_in_front()
    d = desk(CHAT)
    d.titles[CHAT] = ("Telegram.exe", "Notes - YouTube")
    assert not browser.video_in_front()
    desk(ME)
    assert not browser.video_in_front()


def test_a_new_line_in_the_text_is_no_enter(desk):
    d = desk(WEB)
    assert browser.write("Hello\n\nthere\t!") == {"title": "Lo-fi beats - YouTube - Brave"} and d.did == [(WEB, "Hello there !")]


def test_enter_goes_to_the_window_he_works_in_but_never_to_an_exchange(desk):
    d = desk(ME, CHAT, WEB)
    assert browser.command("press enter") == "Enter." and d.did == [(CHAT, (0x0D,), 1)]
    d = desk(ME, SHOP)
    assert browser.command("press enter").startswith("I cannot") and not d.did
    assert browser.command("scroll down") == "Down."                             # looking at it is fine


# ---------------------------------------------------------------- for the server
def test_a_click_lands_behind_the_jarvis_window(desk):
    d = desk(ORB, ME, WEB)
    assert browser.click(0.5, 0.25) == {"title": "Lo-fi beats - YouTube - Brave"}
    assert d.did == [("away", ORB), ("away", ME), (WEB, "click", 500, 125), ("back", ORB)]       # the small one comes back
    assert browser.click(1, 1)["title"] and d.did[-2:] == [(WEB, "click", 999, 499), ("back", ORB)]
    assert browser.click(1.2, 0) == {"error": "no such point"} == browser.click(-1, -1)
    d = desk(ME)
    assert browser.click(0.5, 0.5) == {"error": "no window there"}


@pytest.mark.parametrize("title", [
    "$48,844.7 | BTCUSDT USDⓈ-M Perpetual - Brave", "$153.17 | ANTUS(ANTHROPIC) - Brave", "ANTUS USDⓢ - Brave", "BingX - Brave",
    "UniCredit - Brave", "Amazon.it Checkout - Brave", "PayPal: Summary", "Ödeme - Trendyol", "TradingView", "MetaMask", "Bitwarden",
    "Şifre değiştir - Brave"])
def test_where_money_moves_nothing_is_clicked_or_typed(desk, title):
    d = desk(WEB)
    d.titles[WEB] = ("brave.exe", title)
    assert browser.click(0.5, 0.5) == {"error": "money"} == browser.write("hello", True) and not d.did


def test_typing(desk):
    d = desk(ME, WEB)
    assert browser.write("yarın görüşürüz")["title"] and d.did == [(WEB, "yarın görüşürüz")]
    browser.write("hi", True)
    assert d.did[1:] == [(WEB, "hi"), (WEB, (0x0D,), 1)] and browser.write("") == {"error": "nothing to type"}


@pytest.mark.parametrize("said, screen", [
    ("open the second video", True), ("ikinci videoyu aç", True), ("open the last mail", True), ("şu linki aç", True),
    ("open links awakening", False), ("open youtube", False), ("open mertcan bahar", False), ("youtube aç", False),
    ("open the doge trade", False), ("işlemi aç", False)])
def test_what_has_to_be_looked_for_on_the_screen(said, screen, desk):
    desk(WEB)
    import local_commands as lc
    opened = []
    lc.open_target = lambda n: opened.append(n) or "Opening."
    assert browser.on_screen(said) is screen
    lc.handle(said)
    assert not (screen and opened)


def test_right_after_an_answer_such_a_short_word_is_enough(desk):
    desk(WEB)
    assert browser.knows("scroll down") and browser.knows("sekmeyi kapat") and not browser.knows("more") and not browser.knows("okay great")
    browser.command("scroll down")
    assert browser.knows("more")


def test_without_windows_nothing_happens(monkeypatch):
    monkeypatch.setattr(browser, "_desk", lambda: None)
    assert browser.command("next tab") is None and browser.click(0.5, 0.5)["error"] and browser.write("x")["error"]
