"""The picture of the screen for the server: with the Jarvis window, or (without_me) with what is behind it."""
import base64
import ctypes
import json
import os
import queue
import sys
import types
import urllib.request

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pc_remote  # noqa: E402


@pytest.fixture
def windows(monkeypatch):
    """Windows and Qt as far as the picture needs them; .did is what happened, in order."""
    did, w = [], types.SimpleNamespace(did=None, fault=None)
    w.did = did

    class Window:
        def __init__(self, n, visible):
            self.n, self.visible = n, visible

        isVisible = lambda self: self.visible                                                             # noqa: E731
        winId = lambda self: self.n                                                                       # noqa: E731

    class Picture:
        width = lambda self: 1200                                                                         # noqa: E731

        def save(self, buf, kind, quality):
            buf.got = b"jpeg"

    class Screen:
        def grabWindow(self, n):
            did.append("picture")
            if w.fault:
                raise w.fault
            return Picture()

    class Buffer:
        got = b""
        open = lambda self, mode: None                                                                    # noqa: E731
        data = lambda self: self.got                                                                      # noqa: E731
    core = types.ModuleType("PySide6.QtCore")
    core.QBuffer, core.QIODevice, core.Qt = Buffer, types.SimpleNamespace(WriteOnly=1), types.SimpleNamespace(SmoothTransformation=1)
    gui = types.ModuleType("PySide6.QtGui")
    gui.QGuiApplication = types.SimpleNamespace(
        primaryScreen=Screen, topLevelWindows=lambda: [Window(7, True), Window(8, False), Window(9, True)])
    monkeypatch.setitem(sys.modules, "PySide6", types.ModuleType("PySide6"))
    monkeypatch.setitem(sys.modules, "PySide6.QtCore", core)
    monkeypatch.setitem(sys.modules, "PySide6.QtGui", gui)
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(
        user32=types.SimpleNamespace(SetWindowDisplayAffinity=lambda h, how: did.append((h.value, how))),
        dwmapi=types.SimpleNamespace(DwmFlush=lambda: did.append("drawn"))), raising=False)
    return w


def picture(without_me):
    q = queue.Queue()
    q.without_me = without_me
    pc_remote.grab_screen(q)
    return q.get_nowait()


def test_his_own_windows_are_out_of_the_picture_only_while_it_is_taken(windows):
    assert picture(True) == b"jpeg"
    assert windows.did == [(7, 0x11), (9, 0x11), "drawn", "drawn", "drawn", "picture", (7, 0), (9, 0)]
    windows.did.clear()
    assert picture(False) == b"jpeg" and windows.did == ["picture"]                 # what WhatsApp is sent stays as it was


def test_they_come_back_also_when_the_picture_fails(windows):
    windows.fault = RuntimeError("no screen")
    assert isinstance(picture(True), RuntimeError) and windows.did[-2:] == [(7, 0), (9, 0)]


def test_a_windows_that_cannot_do_it_still_gives_a_picture(windows, monkeypatch):
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(), raising=False)
    assert picture(True) == b"jpeg"


@pytest.mark.parametrize("money", [True, False])
def test_no_picture_for_a_click_on_a_page_with_money(monkeypatch, money):
    sys.modules.setdefault("sounddevice", types.ModuleType("sounddevice"))
    import browser
    monkeypatch.setattr(browser, "money_in_front", lambda: money)
    monkeypatch.setattr(pc_remote, "PORT", 0)
    monkeypatch.setattr(pc_remote, "token", lambda: "t")
    taken = []
    srv = pc_remote.serve(None, lambda without_me: taken.append(1) or b"jpeg")
    try:
        got = [json.loads(urllib.request.urlopen(urllib.request.Request(
            "http://127.0.0.1:%d/screenshot" % srv.server_port, data=json.dumps(body).encode(),
            headers={"X-Token": "t"}), timeout=5).read()) for body in ({"to_click": True}, {})]
    finally:
        srv.shutdown()
        srv.server_close()
    assert ("error" in got[0]) is money and "jpg_b64" in got[1] and len(taken) == (1 if money else 2)      # looking at it is fine


def test_the_window_is_told_which_one(monkeypatch):
    """The picture is taken by the thread of the window; the wish travels with the queue."""
    import common
    monkeypatch.setattr(common, "BRIDGE", types.SimpleNamespace(shot=types.SimpleNamespace(emit=lambda q: q.put(q.without_me))))
    assert pc_remote.screenshot_jpeg(True) is True and pc_remote.screenshot_jpeg() is False


@pytest.mark.parametrize("body, alone", [({}, False), ({"without_me": True}, True)])
def test_the_server_says_which_one_it_wants(monkeypatch, body, alone):
    monkeypatch.setattr(pc_remote, "PORT", 0)
    monkeypatch.setattr(pc_remote, "token", lambda: "t")
    asked = []
    srv = pc_remote.serve(None, lambda without_me: asked.append(without_me) or b"jpeg")
    try:
        got = json.loads(urllib.request.urlopen(urllib.request.Request(
            "http://127.0.0.1:%d/screenshot" % srv.server_port, data=json.dumps(body).encode(),
            headers={"X-Token": "t"}), timeout=5).read())
    finally:
        srv.shutdown()
        srv.server_close()
    assert base64.b64decode(got["jpg_b64"]) == b"jpeg" and asked == [alone]
