"""talk.py: the laptop window and WhatsApp are one Jarvis. The server, Qt and the microphone are faked."""
import os
import sys
import time
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_app_cleanup import APP, load  # noqa: E402


@pytest.fixture
def m(request):
    app = load(os.path.join(APP, "jarvis_app.py"), "app_talk_" + request.node.name[:40].replace("[", "_"))
    app.calls = []
    app.talk.server_call = lambda path, body, timeout=60: app.calls.append((path, body)) or {"reply": "*Page 2* says hi, sir."}
    app.told = []
    app.talk.recent = app.talk.bubble = app.told.append
    app.talk.threading = types.SimpleNamespace(Thread=lambda target, args, daemon: types.SimpleNamespace(start=lambda: target(*args)))
    return app


class List:
    """The window's list of lines, as in jarvis_hud.LogCard."""
    def __init__(self, *items):
        self.items = list(items)

    def push(self, text, at=None):
        self.items.append((at or "NOW") + "  " + text)


# ---------------------------------------------------------------- done here, known everywhere
def test_music_is_told_to_the_server(m):
    assert m.talk.note("play some tarkan", "Playing Kuzu Kuzu by Tarkan.") == "Playing Kuzu Kuzu by Tarkan."
    assert m.calls == [("/note", {"user": "play some tarkan", "reply": "Playing Kuzu Kuzu by Tarkan.", "via": "pc"})]
    for small in ("Volume 40 percent.", "Next track.", "Previous track.", "Already playing, sir."):
        assert m.talk.note("x", small) == small
    assert len(m.calls) == 1


def test_music_works_without_the_server(m):
    m.talk.server_call = lambda *a, **k: 1 / 0
    assert m.talk.note("pause", "Paused.") == "Paused."


def test_a_typed_local_command_is_noted_and_a_question_is_not(m):
    m.lc.handle = lambda text: "Opening youtube." if "youtube" in text else None
    m.think = lambda text, spoken=False: "Fine, sir."
    m.run_text("jarvis open youtube")
    m.run_text("how are you")
    assert [c[1]["user"] for c in m.calls] == ["open youtube"]     # the server remembers a question by itself


# ---------------------------------------------------------------- said there, seen here
def rows(*what):
    now = time.time() - 100
    return [{"t": now + i, "via": via, "u": u, "a": a} for i, (via, u, a) in enumerate(what)]


def test_the_window_opens_with_the_whole_conversation(m):
    chat, notices, seen = List(), List(), {}
    talk = rows(("wa", "trade durum", "*KOPYA TRADE*"), ("pc-voice", "how is it going", "Well, sir."), ("", "older", "Yes."))
    alerts = [[time.time() - 90, "ARC opened\nat 0.033"], [time.time() - 5, "just now"]]
    m.talk.show(chat, notices, {"talk": talk, "alerts": alerts}, seen)
    at = [m.talk.when(r["t"]) for r in talk for _ in "ua"]                  # (the minute may change between two of them)
    assert chat.items == [t + "  " + x for t, x in zip(at, (
        "You (WhatsApp): trade durum", "Jarvis: KOPYA TRADE", "You: how is it going", "Jarvis: Well, sir.", "You: older", "Jarvis: Yes."))]
    assert [i.split("  ")[1] for i in notices.items] == ["ARC opened at 0.033"]     # the fresh one comes by itself, with the chime


def test_afterwards_only_whatsapp_is_added(m):
    chat, notices, seen = List(), List(), {}
    first = rows(("wa", "one", "1"))
    m.talk.show(chat, notices, {"talk": first, "alerts": []}, seen)
    more = first + [{"t": time.time() - 10, "via": "pc-voice", "u": "said here", "a": "2"},
                    {"t": time.time() - 9, "via": "wa-voice", "u": "three", "a": "3"}]
    for _ in range(3):
        m.talk.show(chat, notices, {"talk": more, "alerts": []}, seen)
    assert [i.split("  ")[1] for i in chat.items] == ["You (WhatsApp): one", "Jarvis: 1", "You (WhatsApp): three", "Jarvis: 3"]


def test_what_is_in_the_window_already_is_not_shown_again(m):
    chat, notices, seen = List("NOW  You: hello"), List("NOW  ARC opened at 0.033"), {}
    m.talk.show(chat, notices, {"talk": rows(("pc", "hello", "Hi.")), "alerts": [[time.time() - 60, "ARC opened\nat 0.033"]]}, seen)
    assert len(chat.items) == 1 and len(notices.items) == 1


def test_an_alert_missed_while_the_line_was_down_comes_later(m):
    chat, notices, seen, t = List(), List(), {}, time.time()
    fresh = [[t - 5, "HOME closed"]]
    m.talk.show(chat, notices, {"talk": [], "alerts": fresh}, seen)
    assert notices.items == []
    m.talk.time = types.SimpleNamespace(time=lambda: t + 30, localtime=time.localtime, strftime=time.strftime)
    for _ in range(2):
        m.talk.show(chat, notices, {"talk": [], "alerts": fresh}, seen)
    assert len(notices.items) == 1


def test_he_is_greeted_once_without_a_sound(m):
    chat, seen, back = List(), {}, {"t": 5.0, "text": "Welcome back, sir. While you were away (2 h): *3 mails*."}
    for _ in range(3):
        m.talk.show(chat, List(), {"talk": [], "welcome": back}, seen)
        m.talk.show(chat, List(), {"talk": [], "welcome": None}, seen)
    assert [x.split("Jarvis: ")[-1] for x in chat.items] == ["Welcome back, sir. While you were away (2 h): 3 mails."]
    m.talk.show(chat, List(), {"talk": [], "welcome": dict(back, t=9.0)}, seen)
    assert len(chat.items) == 2


def test_an_older_server_or_none_is_no_trouble(m):
    chat, seen = List(), {}
    m.talk.show(chat, chat, None, seen)
    m.talk.show(chat, chat, {"bingx": None}, seen)
    assert chat.items == [] and seen == {}
    m.talk.show(chat, chat, {"talk": rows(("pc", "from before", "Yes."))}, seen)
    assert len(chat.items) == 2                                    # the first real answer still fills the window


def test_yesterday_has_its_date(m):
    now = time.time()
    assert len(m.talk.when(now)) == 5 and m.talk.when(now - 3 * 86400).startswith(time.strftime("%d.%m", time.localtime(now - 3 * 86400)))


# ---------------------------------------------------------------- files
class Mime:
    def __init__(self, paths=(), text="", image=None):
        self._p, self._t, self._i = paths, text, image

    def hasUrls(self):
        return bool(self._p)

    def urls(self):
        return [types.SimpleNamespace(toLocalFile=lambda p=p: p) for p in self._p]

    def hasText(self):
        return bool(self._t)

    def text(self):
        return self._t

    def hasImage(self):
        return self._i is not None

    def imageData(self):
        return self._i


def test_a_file_is_taken_and_text_is_left_alone(m, tmp_path):
    f = tmp_path / "ders notu.pdf"
    f.write_bytes(b"PDF")
    assert m.talk.grab(Mime([str(f)], text=str(f))) == ("ders notu.pdf", b"PDF")
    assert m.talk.grab(Mime(text="only text")) is None and m.talk.grab(Mime(["", str(tmp_path)])) is None
    assert m.talk.grab(Mime(text="copied from Word", image=object())) is None
    m.talk.MAX_FILE = 2
    assert m.talk.grab(Mime([str(f)])) == ("ders notu.pdf", None)


def test_the_file_goes_with_the_question_and_the_answer_comes_back(m):
    m.talk.give("notes.pdf", b"PDF", "what is on page 2?")
    path, body = m.calls[0]
    assert path == "/doc" and body == {"data_b64": "UERG", "mime": "application/pdf", "name": "notes.pdf",
                                       "caption": "what is on page 2?", "via": "pc"}
    assert m.told == ["Jarvis: Page 2 says hi, sir.", "Page 2 says hi, sir."] and m.STATE["busy"] is False
    m.talk.server_call = lambda *a, **k: 1 / 0
    m.talk.give("x.png", b"P", "")
    assert m.told[-1] == "I could not read that file, sir." and m.STATE["busy"] is False
