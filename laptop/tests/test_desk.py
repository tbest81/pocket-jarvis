"""desk.py talks to Windows; here a small Windows answers and writes down what it was asked."""
import ctypes
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.modules.setdefault("sounddevice", types.ModuleType("sounddevice"))

import desk  # noqa: E402


@pytest.fixture
def win(monkeypatch):
    w = types.SimpleNamespace(did=[], front=1, icons=set(), hidden=set(), cloaked=set(), lets_in=True, all=[1, 2, 3, 4])

    class Fn:                                                    # like a function of a DLL it takes argtypes and restype
        def __init__(self, do):
            self.do = do

        def __call__(self, *a):
            return self.do(*a)

    def send(n, row, size):
        for e in row[:n]:
            k, m = e.is_.key, e.is_.mouse
            w.did.append(("key", k.vk, k.scan, k.flags) if e.kind == 1 else ("mouse", m.flags))
        w.size = size
        return n

    def each(callback, _):
        for h in w.all:
            callback(h, 0)
        return 1

    def rect(h, p):
        p._obj.left, p._obj.top, p._obj.right, p._obj.bottom = 0, 0, 500, 500
        return 1

    def come(h):
        w.did.append(("front?", h))
        if w.lets_in or ("key", desk.ALT, 0, 0) in w.did:
            w.front = h
        return 1

    def pointer(p):
        p._obj.x, p._obj.y = 12, 34
        return 1

    def owner(h, p):
        p._obj.value = 77
        return 1

    def cloak(h, what, p, n):
        p._obj.value = int(h in w.cloaked)
        return 0
    user = types.SimpleNamespace(**{k: Fn(v) for k, v in dict(
        EnumWindows=each, IsWindowVisible=lambda h: h not in w.hidden, IsIconic=lambda h: h in w.icons, GetForegroundWindow=lambda: w.front,
        SetForegroundWindow=come, ShowWindowAsync=lambda h, how: w.did.append(("show", h, how)) or w.icons.discard(h),
        WindowFromPoint=lambda p: 30, GetAncestor=lambda h, how: h // 10, GetWindowRect=rect, GetWindowThreadProcessId=owner,
        GetCursorPos=pointer,
        SetCursorPos=lambda x, y: w.did.append(("cursor", x, y)), GetSystemMetrics=lambda n: (1000, 500)[n], SendInput=send).items()})
    dwm = types.SimpleNamespace(DwmGetWindowAttribute=Fn(cloak))
    monkeypatch.setattr(ctypes, "WinDLL", lambda name: {"user32": user, "dwmapi": dwm}[name], raising=False)
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE, raising=False)
    monkeypatch.setattr(desk.time, "sleep", lambda s: None)
    monkeypatch.setattr(desk, "_desks", [])
    w.desk = desk.desk()
    return w


def test_keys_go_down_and_come_up_in_the_right_order(win):
    win.desk.press((desk.CTRL, desk.SHIFT, 0x54), 1)
    assert win.did == [("key", k, 0, up) for k, up in ((0x11, 0), (0x10, 0), (0x54, 0), (0x54, 2), (0x10, 2), (0x11, 2))]
    assert win.size == 40 or ctypes.sizeof(ctypes.c_void_p) != 8          # Windows refuses any other size
    win.did.clear()
    win.desk.press((0x22,), 2)
    assert win.did == [("key", 0x22, 0, 1), ("key", 0x22, 0, 3)] * 2      # page down is an "extended" key


def test_where_the_mouse_is(win):
    assert win.desk.cursor() == (12, 34)


def test_letters_are_sent_as_they_are(win):
    win.desk.write("ığ😀")
    codes = [ord("ı"), ord("ğ"), 0xD83D, 0xDE00]
    assert win.did == [("key", 0, c, f) for c in codes for f in (4, 6)]


def test_a_click(win):
    win.desk.click(10, 20)
    assert win.did == [("cursor", 10, 20), ("mouse", 2), ("mouse", 4)]


def test_windows_nobody_sees_are_left_out(win):
    win.hidden, win.cloaked = {2}, {3}
    assert win.desk.windows() == [1, 4]
    assert win.desk.at(5, 5) == 3 and win.desk.pid(1) == 77 and win.desk.share(1) == 0.5 and win.desk.size() == (1000, 500)


def test_a_window_is_brought_to_the_front(win):
    assert win.desk.show(1) and not win.did                               # it is there already
    assert win.desk.show(2) and win.did == [("front?", 2)]
    win.did.clear()
    win.lets_in, win.icons = False, {3}                                   # Windows lets nobody in without a key, and it is minimised
    assert win.desk.show(3)
    assert win.did == [("show", 3, 9), ("front?", 3), ("key", 0x12, 0, 0), ("front?", 3), ("key", 0x12, 0, 2)]


def test_out_of_the_way_and_back(win):
    win.desk.away(1, True)
    win.desk.away(2, False)
    win.desk.back(2)
    assert win.did == [("show", 1, 6), ("show", 2, 0), ("show", 2, 8)]


def test_no_windows_no_desk(monkeypatch):
    monkeypatch.setattr(desk, "_desks", [])
    monkeypatch.delattr(ctypes, "WinDLL", raising=False)
    assert desk.desk() is None
