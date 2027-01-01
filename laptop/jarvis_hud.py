"""The window on the laptop: a full-screen display around the orb, or only the orb in a corner. jarvis_app.py starts it and
gives it a controller (state, on_text, on_click_talk, on_toggle_listening, on_quit); the numbers come from GET /status."""
import sys
import os
import json
import math
import re
import time
import random
from collections import deque
from PySide6.QtCore import Qt, QTimer, QPointF, QRectF
from PySide6.QtGui import (QKeySequence, QPainter, QColor, QRadialGradient, QRegion, QFontMetricsF,
                            QPen, QBrush, QGuiApplication, QPainterPath, QFont)
from PySide6.QtWidgets import QApplication, QWidget, QMenu, QLineEdit

import cards
import charts
import scene
import talk
import voice_id
from backdrop import Backdrop
from cards import DIM, INK, col, face
from common import log
from holo import REACH, Holo
from notices import URGENT

DATA = os.path.join(os.path.expanduser("~"), "jarvis-data")
HUD_FILE = os.path.join(DATA, "hud_state.json")
TRIAL = os.path.join(DATA, "figure_trial")           # there for the first seconds in which the graphics card draws, see HUD.light_up
BASE = 200.0           # mini-mode window size (small corner orb)

# One red family, a different shade for each state, so that a glance at the orb tells the state. Amber only when something needs him.
PALETTES = {
    "idle": ((235, 18, 32), (78, 6, 10), (255, 70, 56)),           # vivid true red
    "listening": ((255, 20, 92), (112, 8, 36), (255, 64, 114)),    # pink-red alert
    "thinking": ((226, 24, 66), (96, 8, 34), (255, 92, 104)),      # crimson
    "speaking": ((240, 40, 40), (150, 24, 24), (255, 90, 70)),     # hot coral-red (not orange/yellow)
    "paused": ((102, 40, 40), (54, 22, 22), (132, 64, 58)),
    "warn": ((255, 132, 22), (150, 52, 8), (255, 186, 84)),
    "rest": ((150, 30, 32), (60, 12, 14), (190, 74, 64)),          # "might I request five minutes?"
}


STATUS_URL = "http://127.0.0.1:8765/status"


def fetch_status():
    """Everything the cards show, or None when the server or the tunnel is not reachable."""
    try:
        import urllib.request
        with urllib.request.urlopen(STATUS_URL, timeout=4) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def get_tasks(d):
    """[{"text", "done", "ts"}] or None: the saved dates that are no exams (errands, appointments), and his tasks."""
    if not d:
        return None
    items = d.get("tasks")
    if not items:
        return None
    return [{"text": i.get("text", "-"), "done": bool(i.get("done", False)), "ts": i.get("ts")} for i in items[:30]]


def counting(text, part):
    """The number in the text on its way up from zero: counting("+6.4%", .5) = "+3.2%"."""
    m = re.search(r"\d+(?:\.(\d+))?", text)
    return text if part >= 1 or not m else text[:m.start()] + "%.*f" % (len(m.group(1) or ""), float(m.group(0)) * part) + text[m.end():]


def lay(words, width, size):
    """[(x from the middle, line, word, when, marked)]: lines of about the same length that fit into this width."""
    wide = [QFontMetricsF(face(size, w[2])).horizontalAdvance(w[0]) for w in words]
    space, out = size * .27, []
    total = sum(wide) + space * len(wide)
    goal = min(width, total / math.ceil(total / width) * 1.1) if words else width
    lines, x = [[]], 0.0
    for i, w in enumerate(wide):
        if lines[-1] and x + w > goal:
            lines.append([])
            x = 0.0
        lines[-1].append((i, x))
        x += w + space
    for n, line in enumerate(lines):
        half = (line[-1][1] + wide[line[-1][0]]) / 2 if line else 0
        out += [(at - half, n, words[i][0], words[i][1], words[i][2]) for i, at in line]
    return out


class Said:
    """What is said here and on WhatsApp: it goes to the middle of the window. (Until 31 Dec it had a box of its own, "Recent".)"""

    def __init__(self, tell):
        self.items, self.tell = deque(maxlen=60), tell

    def push(self, text, at=None):
        self.items.append(text)
        if at is None:                                            # just now, no old line
            self.tell(text)


class TextBar(QLineEdit):
    def __init__(self, hud):
        super().__init__()
        self.hud = hud
        self.file = None                 # (name, bytes) that goes along with what he types
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setPlaceholderText("Type a command, sir...")
        self.setFixedSize(360, 44)
        self.setStyleSheet(
            "QLineEdit { background: rgba(13,6,7,248); color: #ffe0d8; "
            "border: 1px solid rgba(182,40,32,170); border-radius: 22px; padding: 0 18px; font-size: 14px; }")
        self.returnPressed.connect(self.submit)

    def submit(self):
        text = self.text().strip()
        self.clear()
        self.hide()
        if self.file:
            (name, data), self.file = self.file, None
            self.hud.log.push("You: [%s] %s" % (name, text))
            talk.give(name, data, text)
        elif text:
            self.hud.log.push("You: " + text)
            self.hud.ctl.on_text(text)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.clear()
            self.hide()
            self.file = None
        elif not (e.matches(QKeySequence.Paste) and self.take(QGuiApplication.clipboard().mimeData())):
            super().keyPressEvent(e)

    def take(self, mime):
        """A dropped or pasted file or picture waits here for his question. False: it was only text."""
        got = talk.grab(mime)
        if got and got[1] is None:
            self.hud.log.push("Jarvis: %s is bigger than 18 MB, sir. Split it, please." % got[0])
        elif got:
            self.file = got
            self.popup()
        return bool(got)

    def popup(self):
        self.setPlaceholderText("%s: what about it? (Enter: summary)" % self.file[0][:24] if self.file else "Type a command, sir...")
        g = self.hud.geometry()
        screen = QGuiApplication.screenAt(g.center()) or QGuiApplication.primaryScreen()
        sg = screen.availableGeometry()
        x = sg.center().x() - self.width() // 2
        y = sg.bottom() - self.height() - 220
        self.move(x, y)
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus()


class HUD(QWidget):
    """Full-screen by default; minimized it is a small orb that stays on top of the other windows."""

    MARGIN = 40
    GAP = 20
    ROW_H = 220            # the lower row
    TALL = 440             # BingX and Market over it, where there is room

    def __init__(self, ctl):
        super().__init__()
        self.ctl = ctl
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAcceptDrops(True)        # a file or picture for Jarvis, see talk.py
        self.seen = {}                   # what talk.show has already put into the lists
        self.mode = "full"
        self.drag = None
        self.moved = False
        self.load_settings()

        self.card_bingx, self.card_market = charts.MoneyCard(), charts.MarketCard()
        self.card_day, self.card_exam, self.card_tasks = cards.DayCard(), cards.ExamCard(), cards.TaskCard()
        self.notices = cards.NoteCard()                 # WhatsApp alerts, under the JARVIS title
        self.log = Said(lambda text: self.stage.note(text, time.time()))
        self.bar = TextBar(self)
        self.cards = {"bingx": self.card_bingx, "market": self.card_market, "today": self.card_day, "exam": self.card_exam,
                      "tasks": self.card_tasks}

        self.t0 = self.last = time.time()
        self.t = 0.0
        self.level_s = 0.0
        self.cur = [list(c) for c in PALETTES["idle"]]
        self.wave_phase = [random.random() * 10 for _ in range(4)]
        self.stage, self.holo, self.sea = scene.Stage(), None, None       # what is shown, the points of light, the ground with its waves
        self.trial, self.awake, self.drawing = 0.0, time.time(), 0.0
        self.free, self.laid, self.wire, self.wired = QRegion(), (None, []), 0.0, None
        self.spent, self.frames, self.told, self.slow, self.odd, self.inside = 0.0, 0, 0.0, 0, False, QRegion()
        self.notices.on_push = lambda text: text.startswith(URGENT) and self.stage.alert(text.lstrip(URGENT + " "), time.time())

        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.timer.start(40)

        self.data_timer = QTimer(self)
        self.data_timer.timeout.connect(self.refresh_data)
        self.data_timer.start(300)   # shows what _poll_loop has fetched last

        self.click_timer = QTimer(self)
        self.click_timer.setSingleShot(True)
        self.click_timer.timeout.connect(self.ctl.on_click_talk)

        self.apply_mode()
        self.refresh_data()

    # -- settings persistence -------------------------------------------------
    def load_settings(self):
        try:
            with open(HUD_FILE) as f:
                d = json.load(f)
        except Exception:
            d = {}
        self.mode = d.get("mode", "full")
        self.mini_xy = (d.get("mini_x"), d.get("mini_y"))

    def save_settings(self):
        try:
            os.makedirs(DATA, exist_ok=True)
            d = {"mode": self.mode}
            if self.mode == "mini":
                d["mini_x"], d["mini_y"] = self.x(), self.y()
            else:
                d["mini_x"], d["mini_y"] = self.mini_xy
            with open(HUD_FILE, "w") as f:
                json.dump(d, f)
        except Exception:
            pass

    # -- layout: Today | Exams | Tasks in the bottom row, BingX and Market as tall panels left and right of the orb
    def apply_mode(self):
        screen = QGuiApplication.primaryScreen()
        sg = screen.availableGeometry()
        was_visible = self.isVisible()
        # The window stays translucent in both modes (set once in __init__, as originally).
        # Toggling it at runtime gave a black square / frozen window on Windows when minimizing.
        if self.mode == "full":
            # a normal top-level window: shows in the taskbar, Alt-Tabs like
            # any other app, can be minimized/switched away from -- no
            # Qt.Tool (that's what was hiding it from Alt-Tab) and no
            # always-on-top (a full-screen window doesn't need it).
            self.setWindowFlags(Qt.FramelessWindowHint)
        else:
            # small persistent corner overlay: stays on top, no taskbar clutter.
            self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.sea = None
        if self.mode == "full":
            self.resize(sg.width(), sg.height())
            self.move(sg.left(), sg.top())
            col_w = (self.width() - 2 * self.MARGIN - 2 * self.GAP) / 3.0
            y_bottom = self.height() - self.ROW_H - self.MARGIN
            tall_h = min(self.TALL, y_bottom - self.GAP - 232)
            tall_y = y_bottom - self.GAP - tall_h
            for i, w in enumerate((self.card_day, self.card_exam, self.card_tasks)):
                w.setParent(self)
                w.setFixedSize(int(col_w), self.ROW_H)
                w.move(int(self.MARGIN + i * (col_w + self.GAP)), y_bottom)
                w.show()

            for w in (self.card_bingx, self.card_market):
                w.setParent(self)
                w.setFixedSize(int(col_w), int(tall_h))
                w.show()
            self.card_bingx.move(self.MARGIN, int(tall_y))
            self.card_market.move(int(self.MARGIN + 2 * (col_w + self.GAP)), int(tall_y))

            # notifications: a small scrolling box under the JARVIS title, never reaching the BingX card
            top = 62
            h = int(min(150, tall_y - self.GAP - top))
            if h >= 80:
                self.notices.setParent(self)
                self.notices.setFixedSize(int(min(460, col_w)), h)
                self.notices.move(self.MARGIN, top)
                self.notices.show()
            else:
                self.notices.hide()
        else:
            size = int(BASE)
            self.resize(size, size)
            mx, my = self.mini_xy
            if mx is not None and my is not None and QGuiApplication.screenAt(QPointF(mx + size // 2, my + size // 2).toPoint()):
                self.move(int(mx), int(my))
            else:
                self.move(sg.right() - size - 16, sg.bottom() - size - 16)
            for w in (*self.cards.values(), self.notices):
                w.hide()
        self.free = QRegion(self.rect())                          # what moves all the time: everything but the cards
        for w in (*self.cards.values(), self.notices):
            if self.mode == "full" and not w.isHidden():
                self.free -= QRegion(w.geometry())
        self.inside = self.free & QRegion(self.middle().adjusted(-self.GAP, 0, self.GAP, self.ROW_H + self.GAP).toRect())
        if was_visible:
            self.show()  # re-apply the new window flags on Windows
        self.save_settings()
        self.update()

    def toggle_mode(self):
        self.mode = "mini" if self.mode == "full" else "full"
        self.apply_mode()

    # -- live data ---------------------------------------------------------
    def _poll_loop(self):
        """A thread of its own asks the server every second, so that the window never waits for the network."""
        while True:
            self._latest = (fetch_status(), time.time())
            if (self._latest[0] or {}).get("on_call"):
                self.ctl.state["on_call"] = time.time()               # talk.on_the_phone()
            time.sleep(1.0)

    def refresh_data(self):
        if not getattr(self, "_poller", None):
            import threading
            self._latest = (None, 0.0)
            self._poller = threading.Thread(target=self._poll_loop, daemon=True)
            self._poller.start()
            return
        d, t = self._latest
        if t == getattr(self, "_applied_t", None):
            return                      # nothing new since last time
        self._applied_t = t
        for card in self.cards.values():
            card.offline = d is None
        d = d or {}
        self.card_bingx.set_data(d.get("bingx"), d.get("curve"))
        self.card_market.lines = d.get("lines") or {}
        self.card_market.set_items(d.get("market"))
        self.card_day.set_items(d.get("today"))
        self.card_exam.set_items(d.get("exams"))
        self.card_tasks.set_items(get_tasks(d))
        talk.show(self.log, self.notices, d, self.seen)

    # -- animation -----------------------------------------------------------
    def tick(self):
        now, state, full = time.time(), self.ctl.state, self.mode == "full"
        dt, self.last, self.t = min(.05, max(0.0, now - self.last)), now, now - self.t0
        st, ease = state.get("ui", "idle"), 1 - math.exp(-dt * 4)
        self.level_s += (float(state.get("level", 0.0)) - self.level_s) * (1 - math.exp(-dt * 11))
        if full:
            self.stage.tick(now, state, self._latest[0] if getattr(self, "_latest", None) else None)
            st = self.stage.mood
        pal = PALETTES.get(st, PALETTES["idle"])
        for i in range(3):
            for j in range(3):
                self.cur[i][j] += (pal[i][j] - self.cur[i][j]) * ease
        busy = st not in ("idle", "starting", "paused") or bool(self.stage.words)
        if full:
            self.awake = now if busy else self.awake              # nothing has happened for a while, or he works in another window: slower
            wait = 250 if self.isMinimized() else 100 if st == "paused" and not busy else 50 if not (busy or self.isActiveWindow()) else \
                33 if now - self.awake > 20 else (16, 22, 33)[self.slow]
            self.play(now, dt, ease)
        else:
            wait = 200 if st == "paused" else (50 if st == "idle" else 33)
            self.update()
        if self.timer.interval() != wait:
            self.timer.setInterval(wait)

    def light_up(self, now):
        """The points of light. A graphics driver that fails can take the whole program with it: a file says that it is being tried, and
        when it is still there at the next start, Jarvis starts with the old ball once."""
        fell = os.path.exists(TRIAL)
        try:
            os.remove(TRIAL) if fell else open(TRIAL, "w").close()
        except OSError:
            pass
        self.holo, self.trial = Holo(graphics=not fell), 0.0 if fell else now + 4
        log("figure:", "drawn by the graphics card" if self.holo.ok else "Jarvis closed while it was tried, the old ball this time" if fell
            else "no graphics card for it, the old ball")

    def trusted(self):
        """The graphics card did it, or he quits: the next start may use it."""
        self.trial = 0.0
        os.path.exists(TRIAL) and os.remove(TRIAL)

    def play(self, now, dt, ease):
        """The next frame of the full screen: only what moves is painted, the cards only when something in them changes."""
        began = time.perf_counter()
        s, ratio = self.stage, self.devicePixelRatioF()
        if self.holo is None:
            self.light_up(now)
        if self.trial and now > self.trial:
            self.trusted()
        if self.sea is None or self.sea.ratio != ratio:
            self.sea = Backdrop(self.width(), self.height(), ratio, self.wave_phase)
        self.odd = not self.odd
        if self.odd:
            self.sea.move(self.t)                                 # the waves are slow: every second frame is enough for them
        self.holo.go(s.figure, s.text)
        self.holo.step(dt, scene.MOODS.get(s.mood, .5), self.level_s)
        for name, card in self.cards.items():
            card.shine(float(name == s.card), float(bool(s.card) and name != s.card), float(s.mood == "warn" and name == s.card), ease)
        self.notices.shine(0.0, float(bool(s.card)) * .6, 0.0, ease)
        self.card_bingx.step(1 - math.exp(-dt * 5))
        self.wired = self.cards.get(s.card, self.wired)
        self.wire += (bool(s.card) - self.wire) * ease
        self.update(self.free if self.odd else self.inside)
        self.spent += time.perf_counter() - began
        if now - self.told > 20:                                  # is it smooth on this laptop? If it takes too long, fewer frames
            if self.told and self.frames > 30:
                each = self.spent / self.frames * 1000
                self.slow = 2 if each > 20 else 1 if each > 12 else 0
                if now - self.t0 < 90 or each > 12:
                    log("screen: %.0f frames a second, %.1f ms of work for each, %.1f of it for the figure" % (
                        self.frames / (now - self.told), each, self.drawing / self.frames * 1000))
            self.told, self.spent, self.drawing, self.frames = now, 0.0, 0.0, 0

    # -- the middle: the figure and the words -----------------------------------
    TEXT_H = 158              # the room for the state, the number and three lines of words

    def middle(self):
        """Between the two tall cards, from the title down to the lower row."""
        col_w = (self.width() - 2 * self.MARGIN - 2 * self.GAP) / 3.0
        return QRectF(self.MARGIN + col_w + self.GAP, 50, col_w, self.height() - self.ROW_H - self.MARGIN - self.GAP - 50)

    def orb_center(self):
        if self.mode == "full":
            m = self.middle()
            return QPointF(m.center().x(), m.top() + (m.height() - self.TEXT_H) * .5)
        return QPointF(self.width() / 2, self.height() / 2)

    def orb_radius(self):
        if self.mode == "full":
            m = self.middle()
            return max(40.0, min((m.height() - self.TEXT_H) * .455, m.width() * .37, 270.0))
        return self.width() * 0.40

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if self.mode != "full":
            return self.draw_ball(p)
        if self.sea is None:
            return p.fillRect(self.rect(), QColor(6, 3, 4))
        began, region = time.perf_counter(), e.region()
        self.sea.paint(p, region)
        if region.intersects(QRegion(0, 0, self.width(), 50)):
            self.draw_head(p)
        if region.intersects(QRegion(self.middle().toRect())):
            self.draw_middle(p, time.time())
            self.frames += 1
        self.spent += time.perf_counter() - began

    def draw_head(self, p):
        f = QFont("Segoe UI Variable Display Semibold", 16)
        if f.family() != "Segoe UI Variable Display Semibold":
            f = QFont("Segoe UI Semibold", 16)  # fallback if that family isn't installed
        f.setCapitalization(QFont.AllUppercase)
        f.setLetterSpacing(QFont.PercentageSpacing, 130)
        p.setFont(f)
        p.setPen(QPen(INK, 0))
        p.drawText(QRectF(48, 20, 400, 30), Qt.AlignLeft | Qt.AlignVCenter, "JARVIS")
        p.setFont(QFont("Segoe UI", 11))
        p.setPen(QPen(DIM, 0))
        p.drawText(QRectF(self.width() - 340, 22, 292, 26), Qt.AlignRight | Qt.AlignVCenter, time.strftime("%H:%M:%S  %a %d %b"))

    def draw_middle(self, p, now):
        s, c, r, m = self.stage, self.orb_center(), self.orb_radius(), self.middle()
        amber = s.mood == "warn"
        strong = (255, 154, 46) if amber else (255, 70, 56)
        if self.wired and self.wire > .02:
            self.draw_wire(p, self.wired.geometry(), c, r, m, strong)
        began = time.perf_counter()
        light = self.holo.picture(r, self.t, self.cur, min(1.5, self.devicePixelRatioF()) if self.slow < 2 else 1.0) if self.holo else None
        self.drawing += time.perf_counter() - began
        if light is None:
            self.draw_ball(p)
        else:
            p.setCompositionMode(QPainter.CompositionMode_Plus)   # light on light
            p.drawImage(QPointF(c.x() - REACH * r, c.y() - REACH * r), light)
            p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        y = c.y() + r + 20
        f = QFont("Segoe UI Semibold", 10)
        f.setCapitalization(QFont.AllUppercase)
        f.setLetterSpacing(QFont.PercentageSpacing, 130)
        p.setFont(f)
        p.setPen(QPen(col(self.cur[0], 255), 0))
        p.drawText(QRectF(c.x() - 150, y, 300, 22), Qt.AlignCenter,
                   {"warn": "needs you", "rest": "on a break"}.get(s.mood, self.ctl.state.get("ui", "idle") if not s.words else s.mood))
        fade = max(0.0, 1 - (now - s.gone) / .5) if s.gone else 1.0
        y += 24
        if s.number:                                              # counts up to what it is
            e = min(1.0, max(0.0, (now - s.since) / 1.1))
            f = QFont("Segoe UI Semibold")
            f.setPixelSize(38)
            p.setFont(f)
            tone = {"good": (120, 220, 130), "bad": (240, 80, 64)}.get(s.tone, strong if amber else (255, 224, 216))
            p.setPen(QPen(col(tone, 255 * fade), 0))
            p.drawText(QRectF(m.left(), y, m.width(), 46), Qt.AlignCenter, counting(s.number, 1 - (1 - e) ** 4))
        y += 46 if s.number else 12
        size = max(17, min(26, int(self.width() * .0145)))
        if s.words is not self.laid[0]:
            self.laid = (s.words, lay(s.words, m.width() - 20, size))
        for x, line, word, at, marked in self.laid[1]:
            a = 1 - (1 - min(1.0, max(0.0, (now - at) / .32))) ** 3
            if a > .01:
                p.setFont(face(size, marked))
                p.setPen(QPen(col(strong if marked else (255, 224, 216), 255 * a * fade), 0))
                p.drawText(QPointF(c.x() + x, y + size * (.95 + 1.28 * line) + 9 * (1 - a)), word)

    def draw_wire(self, p, g, c, r, m, colour):
        """A glow around the card he speaks about, and a line from it to the figure that never crosses the words."""
        for i in range(6):
            p.setPen(QPen(col(colour, 34 * self.wire * (1 - i / 6)), 3))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(g).adjusted(-1.5 - 3 * i, -1.5 - 3 * i, 1.5 + 3 * i, 1.5 + 3 * i), 13 + 3 * i, 13 + 3 * i)
        side = -1 if g.center().x() < c.x() + 1 else 1            # the lower card in the middle is left by its left side
        if g.top() > m.bottom():
            gap = m.left() - self.GAP / 2 if side < 0 else m.right() + self.GAP / 2
            x0 = g.right() if g.right() < gap else g.left() if side < 0 or g.left() > gap else g.right()
            y0, y1 = g.top() + 28.0, c.y() + r * .62
            path = QPainterPath(QPointF(x0, y0))
            path.quadTo(gap, y0, gap, y0 - 12)
            path.lineTo(gap, y1 + 30)
            path.quadTo(gap, y1, gap - side * 30, y1)
            path.lineTo(c.x() + side * r * .92, y1)
        else:
            x0, x1 = (g.right() + 1 if side < 0 else g.left()), c.x() + side * r * 1.08
            y0, y1 = min(g.bottom() - 30.0, max(g.top() + 30.0, c.y() + r * .3)), c.y() + r * .3
            path = QPainterPath(QPointF(x0, y0))
            path.cubicTo((x0 + x1) / 2, y0, (x0 + x1) / 2, y1, x1, y1)
        p.setPen(QPen(col(colour, 215 * self.wire), 1.6))
        p.drawPath(path)
        p.setPen(Qt.NoPen)
        p.setBrush(col((255, 217, 208), 255 * self.wire))
        p.drawEllipse(path.pointAtPercent(self.t * .5 % 1), 3.2, 3.2)

    def draw_ball(self, p):
        """The small orb in the corner, and the big one on a laptop without graphics for the points of light."""
        c, R, t, lvl = self.orb_center(), self.orb_radius(), self.t, self.level_s
        st = self.ctl.state.get("ui", "idle")
        if st == "listening":
            speed, breathe, body = 1.0, 0.02 * math.sin(t * 3) + 0.08 * lvl, 0.4
        elif st == "thinking":
            speed, breathe, body = 1.8, 0.025 * math.sin(t * 2.2), 0.4
        elif st == "speaking":
            speed, breathe, body = 1.4, 0.02 * math.sin(t * 5) + 0.07 * lvl, 0.42
        elif st == "paused":
            speed, breathe, body = 0.0, 0.0, 0.22
        else:
            speed, breathe, body = 0.5, 0.02 * math.sin(t * 1.4), 0.3
        c0, c1, c2 = self.cur
        r = R * (1.0 + breathe)
        path = QPainterPath()
        path.addEllipse(c, r, r)
        p.save()
        p.setClipPath(path)
        b = QRadialGradient(c + QPointF(-r * 0.25, -r * 0.3), r * 1.6)
        b.setColorAt(0.0, col(c2, 255 * body * 0.6))
        b.setColorAt(0.55, col(c1, 255 * body * 0.85))
        b.setColorAt(1.0, col((c1[0] * 0.4, c1[1] * 0.2, c1[2] * 0.2), 255 * body * 1.3))
        p.setBrush(QBrush(b))
        p.setPen(Qt.NoPen)  # the state label's pen was still active here -> thin outline ring around the orb
        p.drawEllipse(c, r, r)
        # Orbiting blobs of colour, added like light (Plus): blended in the normal way their edges showed as rings where they
        # overlap. They are the only motion; he wanted no ring, outline, halo or spoke in any state.
        p.setCompositionMode(QPainter.CompositionMode_Plus)
        for i, cc in enumerate((c0, c1, c2)):
            a = t * speed * (0.7 + 0.35 * i) + i * 2.1
            pos = c + QPointF(math.cos(a) * r * 0.34, math.sin(a * 1.3 + i) * r * 0.34)
            rb = r * (0.68 + 0.08 * math.sin(t * speed + i))
            bg2 = QRadialGradient(pos, rb)
            bg2.setColorAt(0.0, col(cc, 150 * body))
            bg2.setColorAt(0.5, col(cc, 70 * body))
            bg2.setColorAt(1.0, col(cc, 0))
            p.setBrush(QBrush(bg2))
            p.setPen(Qt.NoPen)
            p.drawEllipse(pos, rb, rb)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        p.restore()

    # -- interaction ----------------------------------------------------------
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() or e.mimeData().hasImage():
            e.acceptProposedAction()

    def dropEvent(self, e):
        if self.bar.take(e.mimeData()):
            e.acceptProposedAction()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self.mode == "mini":
            self.drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self.moved = False
        elif e.button() == Qt.RightButton:
            self.show_menu(e.globalPosition().toPoint())

    def mouseMoveEvent(self, e):
        if self.mode == "mini" and self.drag is not None and (e.buttons() & Qt.LeftButton):
            new = e.globalPosition().toPoint() - self.drag
            if (new - self.frameGeometry().topLeft()).manhattanLength() > 3:
                self.moved = True
            self.move(new)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.drag is not None:
            self.drag = None
            if self.moved:
                self.mini_xy = (self.x(), self.y())
                self.save_settings()
            else:
                self.click_timer.start(QApplication.doubleClickInterval())

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.click_timer.stop()
            self.bar.popup()

    def show_menu(self, pos):
        m = QMenu(self)
        m.setStyleSheet(
            "QMenu { background: #0c0505; color: #ffe0d8; border: 1px solid #4a1814; padding: 6px; } "
            "QMenu::item { padding: 6px 18px; } QMenu::item:selected { background: #28100e; }")
        listening = self.ctl.state.get("listening", True)
        a1 = m.addAction("Listening: " + ("on" if listening else "off"))
        voice = m.addAction("Only my voice: " + ("on" if voice_id.active() else "off")) if voice_id.known() else None
        a2 = m.addAction("Type a command")
        a3 = m.addAction("Expand to full HUD" if self.mode == "mini" else "Minimize to orb")
        a4 = m.addAction("Quit")
        act = m.exec(pos)
        if act == a1:
            self.ctl.on_toggle_listening()
        elif act and act == voice:
            voice_id.only_him(not voice_id.active())
        elif act == a2:
            self.bar.popup()
        elif act == a3:
            self.toggle_mode()
        elif act == a4:
            self.trusted()
            self.ctl.on_quit()


def demo():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    class DemoController:
        def __init__(self):
            self.state = {"ui": "idle", "level": 0.0, "listening": True}

        def on_click_talk(self):
            pass

        def on_text(self, text):
            print("typed:", text)

        def on_toggle_listening(self):
            self.state["listening"] = not self.state["listening"]

        def on_quit(self):
            app.quit()

    ctl = DemoController()
    hud = HUD(ctl)
    hud.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    demo()
