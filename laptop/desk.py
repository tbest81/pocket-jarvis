"""The Windows functions behind browser.py: windows, keys and the mouse. A window is its handle; its program and title come from
activity.about()."""
import time

import activity

CTRL, SHIFT, ALT, TAB = 0x11, 0x10, 0x12, 0x09
_desks = []


def desk():
    """The one Desk, or None where there is no Windows."""
    if not _desks:
        try:
            _desks.append(Desk())
        except Exception as e:                              # not Windows
            print("no windows to work with:", repr(e)[:100], flush=True)
            return None
    return _desks[0]


class Desk:
    """The Windows functions this needs. A window is its handle."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes as w
        self.c, self.w, u = ctypes, w, ctypes.WinDLL("user32")
        self.each = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        for name, args, back in (
                ("EnumWindows", (self.each, w.LPARAM), w.BOOL), ("IsWindowVisible", (w.HWND,), w.BOOL), ("IsIconic", (w.HWND,), w.BOOL),
                ("GetForegroundWindow", (), w.HWND), ("SetForegroundWindow", (w.HWND,), w.BOOL), ("WindowFromPoint", (w.POINT,), w.HWND),
                ("ShowWindowAsync", (w.HWND, ctypes.c_int), w.BOOL), ("GetAncestor", (w.HWND, w.UINT), w.HWND),
                ("GetWindowRect", (w.HWND, ctypes.POINTER(w.RECT)), w.BOOL), ("SetCursorPos", (ctypes.c_int, ctypes.c_int), w.BOOL),
                ("GetCursorPos", (ctypes.POINTER(w.POINT),), w.BOOL),
                ("GetWindowThreadProcessId", (w.HWND, ctypes.POINTER(w.DWORD)), w.DWORD),
                ("GetSystemMetrics", (ctypes.c_int,), ctypes.c_int)):
            fn = getattr(u, name)
            fn.argtypes, fn.restype = args, back

        u16, u32, i32 = ctypes.c_uint16, ctypes.c_uint32, ctypes.c_int32

        class Key(ctypes.Structure):
            _fields_ = [("vk", u16), ("scan", u16), ("flags", u32), ("time", u32), ("extra", ctypes.c_size_t)]

        class Mouse(ctypes.Structure):
            _fields_ = [("dx", i32), ("dy", i32), ("data", u32), ("flags", u32), ("time", u32), ("extra", ctypes.c_size_t)]

        class Either(ctypes.Union):
            _fields_ = [("key", Key), ("mouse", Mouse)]

        class Input(ctypes.Structure):
            _fields_ = [("kind", u32), ("is_", Either)]
        self.u, self.Key, self.Mouse, self.Either, self.Input = u, Key, Mouse, Either, Input
        self.dwm = ctypes.WinDLL("dwmapi")
        self.dwm.DwmGetWindowAttribute.argtypes = (w.HWND, w.DWORD, ctypes.c_void_p, w.DWORD)
        u.SendInput.argtypes, u.SendInput.restype = (w.UINT, ctypes.POINTER(Input), ctypes.c_int), w.UINT

    def _send(self, *events):
        row = (self.Input * len(events))(*events)
        self.u.SendInput(len(events), row, self.c.sizeof(self.Input))

    def _key(self, vk, up=False):
        flags = (2 if up else 0) | (1 if 0x21 <= vk <= 0x28 else 0)                      # arrows, page up and down are "extended" keys
        return self.Input(1, self.Either(key=self.Key(vk, 0, flags, 0, 0)))

    def press(self, keys, times):
        for _ in range(times):
            self._send(*[self._key(k) for k in keys], *[self._key(k, True) for k in reversed(keys)])
            time.sleep(0.03)

    def write(self, text):
        raw = text.encode("utf-16-le")
        for i in range(0, len(raw), 2):                      # as characters, so the keyboard layout does not matter
            unit = raw[i] | raw[i + 1] << 8
            self._send(*[self.Input(1, self.Either(key=self.Key(0, unit, 4 | up, 0, 0))) for up in (0, 2)])
            time.sleep(0.004)

    def click(self, x, y):
        self.u.SetCursorPos(x, y)
        time.sleep(0.06)
        self._send(*[self.Input(0, self.Either(mouse=self.Mouse(0, 0, 0, f, 0, 0))) for f in (2, 4)])     # left button down, up

    def cursor(self):
        p = self.w.POINT()
        self.u.GetCursorPos(self.c.byref(p))
        return p.x, p.y

    def size(self):
        return self.u.GetSystemMetrics(0), self.u.GetSystemMetrics(1)

    def front(self):
        return self.u.GetForegroundWindow()

    def windows(self):
        """All that can be seen, from the front to the back."""
        found = []
        self.u.EnumWindows(self.each(lambda h, _: found.append(h) or True), 0)
        return [h for h in found if self.u.IsWindowVisible(h) and not self._cloaked(h)]

    def _cloaked(self, win):
        """Windows keeps some windows "visible" that nobody sees: sleeping Store apps, those of another desktop."""
        n = self.w.DWORD()
        self.dwm.DwmGetWindowAttribute(win, 14, self.c.byref(n), 4)
        return n.value != 0

    def about(self, win):
        return activity.about(win)

    def pid(self, win):
        n = self.w.DWORD()
        self.u.GetWindowThreadProcessId(win, self.c.byref(n))
        return n.value

    def small(self, win):
        return bool(self.u.IsIconic(win))

    def at(self, x, y):
        win = self.u.WindowFromPoint(self.w.POINT(x, y))
        return win and self.u.GetAncestor(win, 2)

    def share(self, win):
        """How much of the screen it covers."""
        r, (wide, high) = self.w.RECT(), self.size()
        self.u.GetWindowRect(win, self.c.byref(r))
        return (r.right - r.left) * (r.bottom - r.top) / float(wide * high or 1)

    def away(self, win, big):
        self.u.ShowWindowAsync(win, 6 if big else 0)         # minimised, or hidden for the moment of the click
        time.sleep(0.4 if big else 0.1)

    def back(self, win):
        self.u.ShowWindowAsync(win, 8)                       # shown again without taking the keyboard

    def show(self, win):
        """Brings it to the front. Windows lets a program in the background do that only right after a key of its own."""
        if self.u.IsIconic(win):
            self.u.ShowWindowAsync(win, 9)
            time.sleep(0.3)
        for trick in (False, True, True):
            if self.front() == win:
                return True
            if trick:
                self._send(self._key(ALT))
            self.u.SetForegroundWindow(win)
            if trick:
                self._send(self._key(ALT, True))
            time.sleep(0.15)
        return self.front() == win
