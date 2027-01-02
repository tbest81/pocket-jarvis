"""activity.py: what is in front on the laptop, without Windows. The titles are made up like the real ones."""
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_app_cleanup import APP, load  # noqa: E402


@pytest.fixture
def m():
    app = load(os.path.join(APP, "jarvis_app.py"), "app_activity")
    a = app.activity
    a.lines = []
    a.log = lambda *x: a.lines.append(" ".join(map(str, x)))
    return a


@pytest.mark.parametrize("program, title, want", [
    ("brave.exe", "(15) WhatsApp - Brave", ("chat", "WhatsApp")),
    ("brave.exe", "ABCUSDT Perpetual Futures 0.0142 | BingX - Brave", ("trading", "BingX")),
    ("brave.exe", "Some funny video - YouTube - Brave", ("video", "YouTube")),
    ("brave.exe", "Sınava 1 gün kala ben - YouTube - Brave", ("video", "YouTube")),
    ("brave.exe", "Exam season in a nutshell - YouTube - Brave", ("video", "YouTube")),
    ("brave.exe", "Lecture 5: derivatives - YouTube - Brave", ("study", "lecture, derivatives")),
    ("brave.exe", "TYT Kimya konu anlatımı - YouTube - Brave", ("study", "kimya")),
    ("brave.exe", "Actions - someone/project - GitHub - Brave", ("jarvis", "code")),
    ("chrome.exe", "Home / X - Google Chrome", ("social", "X")),
    ("Claude.exe", "Claude", ("claude", "Claude")),
    ("claude.exe", "Jarvis handover - Claude", ("jarvis", "Jarvis")),
    ("claude.exe", "Gift ideas - Claude", ("claude", "Claude, a named chat")),
    ("powershell.exe", "root@server: ~", ("jarvis", "code")), ("powershell.exe", "root@jarvis: ~", ("jarvis", "Jarvis")),
    ("Code.exe", "lab3.py - python course - Visual Studio Code", ("study", "python")),
    ("WhatsApp.Root.exe", "WhatsApp", ("chat", "WhatsApp")), ("Spotify.exe", "A - Song", ("music", "Spotify")),
    ("javaw.exe", "Minecraft 1.21", ("game", "Minecraft")), ("cs2.exe", "Counter-Strike 2", ("game", "a game")),
    ("pythonw.exe", "Jarvis", ("other", "the Jarvis window")), ("explorer.exe", "Downloads", ("other", "Windows")),
    ("notepad.exe", "secret plans.txt - Notepad", ("other", "notepad")), ("brave.exe", "2 x 3 - Brave", ("web", "a web page")),
    ("ApplicationFrameHost.exe", "Netflix", ("video", "a film or series")),
    ("LockApp.exe", "Windows Default Lock Screen", None), ("", "", None)])
def test_what_is_in_front(m, program, title, want):
    assert m.kind(program, title) == want


@pytest.mark.parametrize("title, words", [
    ("Limits and continuity | Calculus 1 - YouTube", "limits and, calculus"), ("Lecture 12.pdf", "lecture"),
    ("(2) Moodle: week 5", "moodle"),
    ("Kimya mid-term 2 - Claude", "kimya, mid-term"), ("Derivative examples, derivative rules - Google Search", "derivative")])
def test_of_a_study_page_only_the_words_are_told(m, title, words):
    assert m.kind("brave.exe", title + " - Brave") == ("study", words)


@pytest.mark.parametrize("title", ["Teacher gives student an exam - Pornhub.com", "Python lessons with - XVIDEOS.COM", "Free porn videos",
                                   "Private lecture | xHamster", "Exam room 18+", "NSFW : reddit.com", "Sexy slides - YouTube"])
def test_adult_pages_are_not_recorded_at_all(m, title):
    """29 Dec, he asked. Until then "an exam" in such a title would have made it study, with the whole title."""
    assert m.kind("brave.exe", title + " - Brave") is None and m.kind("firefox.exe", title) is None
    w = m.Watch()
    w.look(0, "powershell.exe", "x", 0)
    w.look(10, "powershell.exe", "x", 0)
    for t in range(15, 300, 5):
        w.look(t, "brave.exe", title + " - Brave", 0)
    assert w.spans() == [[0, 15, "jarvis", "code"]] and not m.lines


def test_his_subjects_come_from_the_server(m):
    assert m.kind("brave.exe", "Thermodynamics week 3 - Brave") == ("web", "a web page")
    assert m.kind("brave.exe", "Thermodynamics week 3 - Brave", ("thermodynamics",)) == ("study", "thermodynamics")
    assert m.kind("AcroRd32.exe", "Thermodynamics.pdf - Adobe", ("thermodynamics",))[0] == "study"
    assert m.kind("AcroRd32.exe", "contract.pdf - Adobe", ("thermodynamics",)) == ("document", "a PDF")


@pytest.mark.parametrize("program, title", [
    ("brave.exe", "residence_permit_name.pdf - Brave"), ("brave.exe", "Something very private - Brave"),
    ("brave.exe", "SomeBank Online - Brave"),
    ("brave.exe", "Re: your results - x@y.z - Gmail - Brave"), ("brave.exe", "Someone (@name) - Instagram - Brave"),
    ("brave.exe", "Someone else - WhatsApp - Brave"), ("claude.exe", "My health question - Claude"),
    ("winword.exe", "diary.docx - Word"), ("Telegram.exe", "A Friend"),
    ("firefox.exe", "What a film! - Netflix \u2014 Mozilla Firefox Private Browsing")])
def test_no_other_title_leaves_the_laptop(m, program, title):
    name, secret = m.kind(program, title)[1], "residence private somebank results someone health diary friend film!"
    assert not any(w in name.lower() for w in secret.split())


# ---------------------------------------------------------------- times
def test_spans(m):
    w = m.Watch()
    for t in range(0, 60, 5):
        w.look(t, "powershell.exe", "x", 0)
    for t in range(60, 180, 5):
        w.look(t, "brave.exe", "a - YouTube - Brave" if t % 10 else "b - YouTube - Brave", 0)
    assert w.spans() == [[0, 60, "jarvis", "code"], [60, 175, "video", "YouTube"]]
    assert m.lines == ["activity: 60 s jarvis (code)"]


def test_a_window_passed_on_the_way_is_nothing(m):
    w = m.Watch()
    w.look(0, "explorer.exe", "", 0)
    w.look(3, "powershell.exe", "x", 0)
    w.look(9, "powershell.exe", "x", 0)
    assert w.spans() == [[3, 9, "jarvis", "code"]]


def test_the_app_starts_it():
    assert "activity.loop" in open(os.path.join(APP, "jarvis_app.py"), encoding="utf-8").read()


def test_when_he_leaves_the_time_ends_with_his_last_touch(m):
    w = m.Watch()
    for t in range(0, 900, 5):
        w.look(t, "powershell.exe", "x", max(0, t - 100))
    assert w.spans() == [[0, pytest.approx(100, abs=6), "jarvis", "code"]] and w.now is None
    w.look(900, "powershell.exe", "x", 0)
    w.look(905, "powershell.exe", "x", 0)
    assert w.spans()[1][:2] == [900, 905]


def test_a_video_needs_no_hands(m):
    w = m.Watch()
    for t in range(0, 1800, 5):
        w.look(t, "brave.exe", "a - YouTube - Brave", t)
    assert w.spans() == [[0, 1795, "video", "YouTube"]]


def _film(w, start, minutes, idle=0, sound=True, title="Scarface izle - film - Brave"):
    """He looks at it for so many minutes without touching anything; idle: since when already."""
    for t in range(start, start + 60 * minutes, 5):
        w.look(t, "brave.exe", title, idle + t - start, sound)
    return start + 60 * minutes


def test_a_long_film(m):
    """170 minutes without a touch, then it is over and silent. Until 1 Jan nothing of it was counted from the 45th minute on."""
    w = m.Watch()
    end = _film(w, 0, 170)
    _film(w, end, 30, idle=end, sound=False)
    assert w.spans() == [[0, pytest.approx(170 * 60, abs=10), "video", "a film or series"]]


def test_a_film_on_a_page_that_does_not_say_so(m):
    w, title = m.Watch(), "Scarface 1983 1080p - some site - Brave"
    w.look(0, "brave.exe", "some site - Brave", 0, False)
    w.look(60, "brave.exe", title, 0, False)
    end = _film(w, 65, 120, title=title)
    w.look(end, "brave.exe", title, 0, True)                                     # he makes it louder: still the same film
    assert w.spans()[-1] == [60, end, "video", "a film or series"] and w.spans()[0][2] == "web"
    w.look(end + 5, "brave.exe", "some site - Brave", 0, True)
    assert w.now[2] == "web"


def test_a_paper_is_not_read_by_the_music(m):
    """Music plays, the exercises are in front, and he is in the kitchen."""
    w = m.Watch()
    for t in range(0, 3600, 5):
        w.look(t, "brave.exe", "Exercises 4 | Moodle - Brave", t, True)
    assert not w.spans() or w.spans()[0][1] <= 600


def test_a_film_that_was_stopped(m):
    w = m.Watch()
    end = _film(w, 0, 20)
    _film(w, end, 60, idle=end, sound=False)                                     # he has stopped it and gone to eat
    assert w.spans()[0][1] == pytest.approx(20 * 60, abs=10) and len(w.spans()) == 1
    w.look(end + 3600, "brave.exe", "Scarface izle - film - Brave", 0, True)
    w.look(end + 3605, "brave.exe", "Scarface izle - film - Brave", 0, True)
    assert w.spans()[1][:2] == [end + 3600, end + 3605]


def test_asleep_over_a_series(m):
    w = m.Watch()
    _film(w, 0, 400)
    assert len(w.spans()) == 1 and w.spans()[0][1] <= 180 * 60 and w.now is None


def test_music_behind_another_window_keeps_nobody_there(m):
    w = m.Watch()
    for t in range(0, 3600, 5):
        w.look(t, "powershell.exe", "x", t, True)
    assert w.spans() == [[0, pytest.approx(0, abs=6), "jarvis", "code"]] or not w.spans()


def test_the_last_minute_is_told_before_he_quits(m, monkeypatch):
    sent, w = [], m.Watch()
    monkeypatch.setattr(m, "port_open", lambda: True)
    monkeypatch.setattr(m, "server_call", lambda path, body, timeout: sent.append((path, body["spans"], timeout, body["since"] > 0)))
    m._watch[:] = [w]
    m.farewell()
    assert not sent
    w.look(0, "powershell.exe", "x", 0)
    w.look(40, "powershell.exe", "x", 0)
    m.farewell()
    assert sent == [("/activity", [[0, 40, "jarvis", "code"]], 2, True)]
    monkeypatch.setattr(m, "server_call", lambda *a, **k: 1 / 0)
    m.farewell()
    assert any("was not told" in x for x in m.lines)
    monkeypatch.setattr(m, "port_open", lambda: False)
    monkeypatch.setattr(m, "server_call", lambda *a, **k: sent.append("waited"))
    m.farewell()
    assert sent[-1] != "waited"


def test_sleep_and_the_lock_screen_are_no_time(m):
    w = m.Watch()
    w.look(0, "brave.exe", "news - Brave", 0)
    w.look(30, "brave.exe", "news - Brave", 0)
    w.look(4000, "brave.exe", "news - Brave", 0)
    w.look(4010, "LockApp.exe", "", 0)
    w.look(4020, "LockApp.exe", "", 0)
    assert w.spans() == [[0, 30, "web", "a web page"], [4000, 4010, "web", "a web page"]]


# ---------------------------------------------------------------- the loop
class Stop(BaseException):
    pass


@pytest.fixture
def run(m):
    """The loop on a fake clock; answers: what the server says, one after the other (the last one again and again)."""
    def go(answers, seconds, front=lambda t: ("brave.exe", "x - YouTube - Brave", 0)):
        clock, sent, looked = [1000.0], [], []

        def sleep(s):
            clock[0] += s
            if clock[0] > 1000 + seconds:
                raise Stop
        m.time = types.SimpleNamespace(time=lambda: clock[0], sleep=sleep)
        m.sys = types.SimpleNamespace(platform="win32", stderr=None)
        m.faulthandler = types.SimpleNamespace(enable=lambda f: None)
        m.front = lambda: looked.append(clock[0]) or front(clock[0])

        def call(path, body, timeout):
            sent.append((clock[0], [list(x) for x in body["spans"]]))
            got = answers[min(len(sent), len(answers)) - 1]
            if isinstance(got, Exception):
                raise got
            return got
        m.server_call = call
        with pytest.raises(Stop):
            m.loop()
        return sent, looked
    return go


def test_nothing_is_looked_at_before_the_server_wants_it(m, run):
    sent, looked = run([{"on": False}], 400)
    assert not looked and all(not spans for _, spans in sent)
    sent, looked = run([RuntimeError("unknown route")], 1200)             # an older server
    assert not looked and len(sent) < 9 and len([line for line in m.lines if "failed" in line]) == 1


def test_spans_are_sent_every_minute_and_kept_when_the_line_is_down(m, run):
    sent, _ = run([{"on": True}, {"on": True}, RuntimeError("down"), {"on": True}], 300,
                  lambda t: ("brave.exe", "x - YouTube - Brave", 0) if t < 1130 else ("powershell.exe", "x", 0))
    assert sent[1][1] == [[1005, 1060, "video", "YouTube"]]
    failed, after = sent[2][1], sent[3][1]
    assert failed == [[1005, 1120, "video", "YouTube"]]
    assert after[0][:2] == [1005, 1130] and len(after) == 2                           # the whole of it is sent again
    assert len([line for line in m.lines if "failed" in line]) == 1
    assert [x[2] for x in sent[4][1]] == ["jarvis"]                                   # what has arrived is not sent again


def test_stopping_ends_it_within_a_minute(run):
    sent, looked = run([{"on": True}, {"on": False}], 600)
    assert max(looked) <= sent[1][0] and sent[-1][1] == []


def test_the_words_are_used(run):
    sent, _ = run([{"on": True, "words": ["thermodynamics"]}], 130, lambda t: ("brave.exe", "Thermodynamics - Brave", 0))
    assert sent[-1][1][0][2:] == ["study", "thermodynamics"]


# ---------------------------------------------------------------- the Windows functions, faked
def test_front_asks_windows_and_closes_what_it_opens(m, monkeypatch):
    import ctypes
    closed, loads = [], []

    class Fn:
        def __init__(self, do):
            self.do = do

        def __call__(self, *a):
            return self.do(*a)

    def last(p):
        p._obj.time = 90_000
        return 1

    def title(hwnd, buf, n):
        buf.value = "Lecture 12.pdf - Brave"
        return 5

    def path(handle, flags, buf, size):
        buf.value = r"C:\Program Files\BraveSoftware\brave.exe"
        return 1
    user = types.SimpleNamespace(GetForegroundWindow=Fn(lambda: 7), InternalGetWindowText=Fn(title), GetLastInputInfo=Fn(last),
                                 GetWindowThreadProcessId=Fn(lambda h, p: 1))
    kernel = types.SimpleNamespace(OpenProcess=Fn(lambda *a: 55), QueryFullProcessImageNameW=Fn(path), CloseHandle=Fn(closed.append),
                                   GetTickCount=Fn(lambda: 100_000))
    monkeypatch.setattr(ctypes, "WinDLL", lambda name: loads.append(name) or {"user32": user, "kernel32": kernel}[name], raising=False)
    m._windows.clear()
    assert m.front() == m.front() == ("brave.exe", "Lecture 12.pdf - Brave", 10.0)
    assert closed == [55, 55] and loads == ["user32", "kernel32"]
    kernel.GetTickCount.do = lambda: 5_000                       # the counter starts again after 49 days
    assert m.front()[2] == pytest.approx((5_000 + 2**32 - 90_000) / 1000)
    user.GetForegroundWindow.do = lambda: None
    assert m.front()[:2] == ("", "")
    m._windows.clear()


def test_the_log_shows_that_it_works(m, run):
    run([{"on": True}], 200)
    assert m.lines[:2] == ["activity: watching", "activity: first look: ('video', 'YouTube')"] and len(m.lines) == 2
