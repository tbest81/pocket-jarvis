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
from PySide6.QtGui import (QKeySequence, QPainter, QColor, QLinearGradient, QRadialGradient, QRegion, QFontMetricsF,
                            QPen, QBrush, QGuiApplication, QPainterPath, QFont)
from PySide6.QtWidgets import QApplication, QWidget, QMenu, QLineEdit

import scene
import talk
import voice_id
from backdrop import Backdrop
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
    "thinking": ((205, 24, 110), (90, 10, 48), (235, 60, 150)),    # wine/magenta-red
    "speaking": ((240, 40, 40), (150, 24, 24), (255, 90, 70)),     # hot coral-red (not orange/yellow)
    "paused": ((102, 40, 40), (54, 22, 22), (132, 64, 58)),
    "warn": ((255, 132, 22), (150, 52, 8), (255, 186, 84)),
    "rest": ((150, 30, 32), (60, 12, 14), (190, 74, 64)),          # "might I request five minutes?"
}
ACCENT = QColor(255, 16, 16, 255)  # pure vivid red (not muted/brownish)
TEXT = QColor(255, 224, 216)
DIM = QColor(176, 96, 92)
GOOD = QColor(120, 220, 130)       # PnL up -- kept readable even in a red theme
BAD = QColor(240, 80, 64)          # PnL down


def col(rgb, a):
    return QColor(int(rgb[0]), int(rgb[1]), int(rgb[2]), int(max(0, min(255, a))))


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


def pnl_line(pos):
    """The result of a position as text, and whether it is a gain. (It once showed "+0 USDT (+-0.5%)".)"""
    pnl, pct = (pos.get("pnl") or 0) + 0.0, (pos.get("pnl_pct") or 0) + 0.0
    return "PnL %+g USDT  (%+g%%)" % (pnl, pct), (pnl or pct) >= 0


def counting(text, part):
    """The number in the text on its way up from zero: counting("+6.4%", .5) = "+3.2%"."""
    m = re.search(r"\d+(?:\.(\d+))?", text)
    return text if part >= 1 or not m else text[:m.start()] + "%.*f" % (len(m.group(1) or ""), float(m.group(0)) * part) + text[m.end():]


_fonts = {}


def words_font(size, marked):
    if (size, marked) not in _fonts:
        f = QFont("Segoe UI Semibold" if marked else "Segoe UI")
        f.setPixelSize(size)
        _fonts[size, marked] = f
    return _fonts[size, marked]


def lay(words, width, size):
    """[(x from the middle, line, word, when, marked)]: lines of about the same length that fit into this width."""
    wide = [QFontMetricsF(words_font(size, w[2])).horizontalAdvance(w[0]) for w in words]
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


def countdown(ts):
    """'23d 14h 05m' until an epoch timestamp; None if no timestamp."""
    if not ts:
        return None
    left = int(ts - time.time())
    if left <= 0:
        return "now"
    d, rem = divmod(left, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    return ("%dd %02dh %02dm" % (d, h, m)) if d else ("%dh %02dm" % (h, m))


class Card(QWidget):
    """A rounded panel with a title; what is in it the subclasses paint (body). lit and back (0..1): Jarvis speaks about it, or about
    another one."""
    offline, lit, back, amber, on_push = False, 0.0, 0.0, 0.0, None

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0, 0, self.width(), self.height())
        self.draw_header(p, r)
        self.body(p, r)
        if self.back > .01:                                       # another card is spoken about: this one steps back
            p.setClipping(False)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(6, 3, 4, int(165 * self.back)))
            p.drawRoundedRect(r, 18, 18)
        p.end()

    def shine(self, lit, back, amber, ease):
        """Moves towards being lit or standing back; painted again only while that changes."""
        old = self.lit, self.back, self.amber
        self.lit, self.back, self.amber = (a + (b - a) * ease if abs(b - a) > .004 else b for a, b in zip(old, (lit, back, amber)))
        if (self.lit, self.back, self.amber) != old:
            self.update()

    def __init__(self, title, w, h):
        super().__init__()
        self.title = title
        self.setFixedSize(w, h)
        self.setAttribute(Qt.WA_TranslucentBackground)

    # -- row scrolling shared by the list cards (mouse wheel, thin bar on the right like Recent)
    first = 0

    def wheelEvent(self, e):
        steps = -int(e.angleDelta().y() / 120) or (-1 if e.angleDelta().y() > 0 else 1)
        self.first = max(0, self.first + steps)      # clamped against the list length in paint
        self.update()
        e.accept()

    def visible_rows(self, n, shown):
        """Clamp the scroll offset and return the slice of row indexes to draw."""
        self.first = max(0, min(self.first, max(0, n - shown)))
        return range(self.first, min(n, self.first + shown))

    def draw_scrollbar(self, p, top, view_h, n, shown):
        if n <= shown:
            return
        bar_h = max(18.0, view_h * shown / n)
        pos = self.first / float(n - shown)
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(col((200, 40, 40), 110)))
        p.drawRoundedRect(QRectF(self.width() - 10, top + pos * (view_h - bar_h), 3, bar_h), 1.5, 1.5)

    def draw_empty(self, p, r, msg):
        p.setPen(QPen(DIM, 0))
        p.setFont(QFont("Segoe UI", 12))
        p.drawText(QRectF(22, 42, r.width() - 40, 24), Qt.AlignLeft | Qt.AlignVCenter, "Server unreachable" if self.offline else msg)

    def draw_header(self, p, r):
        path = QPainterPath()
        path.addRoundedRect(r.adjusted(.7, .7, -.7, -.7), 18, 18)
        g = self.lit
        edge = (255, 24 + 130 * self.amber, 24)
        p.setPen(QPen(col(edge, 170 + 85 * g), 1.3 + .5 * g))
        p.setBrush(QColor(int(16 + 16 * g), int(7 + 3 * g), int(8 + 3 * g), 244))
        p.drawPath(path)
        accent = QPainterPath()
        accent.addRoundedRect(QRectF(0, 10, 4, r.height() - 20), 2, 2)
        p.setPen(Qt.NoPen)
        p.setBrush(col(edge, 255))
        p.drawPath(accent)
        f = QFont("Segoe UI Semibold", 10)
        f.setCapitalization(QFont.AllUppercase)
        f.setLetterSpacing(QFont.PercentageSpacing, 120)
        p.setPen(QPen(TEXT if g > .5 else DIM, 0))
        p.setFont(f)
        p.drawText(QRectF(22, 12, r.width() - 40, 20), Qt.AlignLeft | Qt.AlignVCenter, self.title)


class BingXCard(Card):
    def __init__(self, w, h):
        super().__init__("BingX", w, h)
        self.data, self.track = None, deque(maxlen=720)           # (when, equity) every few seconds since the app was opened

    def set_data(self, d):
        self.data = d
        try:
            v, now = float(str((d or {})["equity"]).replace(",", "")), time.time()
            if not self.track or now - self.track[-1][0] >= 5:
                self.track.append((now, v))
        except (KeyError, ValueError):
            pass
        self.update()

    def draw_track(self, p, box):
        """How the equity has gone since then, where the positions leave room."""
        low, high = min(v for _, v in self.track), max(v for _, v in self.track)
        t0, t1 = self.track[0][0], self.track[-1][0]
        if box.height() < 56 or t1 - t0 < 60 or high <= low:
            return
        path = QPainterPath()
        for i, (t, v) in enumerate(self.track):
            at = QPointF(box.left() + box.width() * (t - t0) / (t1 - t0), box.bottom() - (box.height() - 16) * (v - low) / (high - low))
            path.lineTo(at) if i else path.moveTo(at)
        p.setPen(QPen(col((255, 70, 56), 230), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)
        path.lineTo(box.right(), box.bottom() + 6)
        path.lineTo(box.left(), box.bottom() + 6)
        fill = QLinearGradient(box.topLeft(), box.bottomLeft())
        fill.setColorAt(0, col((255, 24, 24), 60))
        fill.setColorAt(1, col((255, 24, 24), 0))
        p.fillPath(path, QBrush(fill))
        p.setPen(QPen(DIM, 0))
        p.setFont(QFont("Segoe UI", 8))
        m = int((t1 - t0) / 60)
        p.drawText(QRectF(box.left(), box.top() - 14, box.width(), 14), Qt.AlignRight,
                   "last %d min" % m if m < 60 else "last %d h" % (m // 60))

    def body(self, p, r):
        d = self.data
        if not d:
            return self.draw_empty(p, r, "No BingX data")
        # big equity figure -- fills the tall card instead of leaving it mostly empty
        p.setPen(QPen(TEXT, 0))
        p.setFont(QFont("Segoe UI Semibold", 30))
        p.drawText(QRectF(22, 44, r.width() - 40, 50), Qt.AlignLeft | Qt.AlignVCenter,
                   str(d.get("equity", "-")) + " USDT")
        p.setPen(QPen(DIM, 0))
        p.setFont(QFont("Segoe UI", 10))
        p.drawText(QRectF(24, 94, r.width() - 40, 18), Qt.AlignLeft | Qt.AlignVCenter, "EQUITY")
        # open positions: one row each, scrolls when there are more than fit
        positions = d.get("positions")
        if positions is None:
            positions = [dict(d["position"], pnl=d.get("pnl", 0), pnl_pct=d.get("pnl_pct", 0))] if d.get("position") else []
        top, bottom = 128.0, r.height() - 40
        if not positions:
            p.setPen(QPen(DIM, 0))
            p.setFont(QFont("Segoe UI", 12))
            p.drawText(QRectF(22, top, r.width() - 40, 24), Qt.AlignLeft | Qt.AlignVCenter, "No open position")
        else:
            row_h = 46.0
            shown = max(1, int((bottom - top) // row_h))
            rows = self.visible_rows(len(positions), shown)
            self.draw_scrollbar(p, top, row_h * shown, len(positions), shown)
            y = top
            for pos in (positions[i] for i in rows):
                side_col = GOOD if pos.get("side") == "LONG" else BAD
                p.setFont(QFont("Segoe UI Semibold", 12))
                p.setPen(QPen(side_col, 0))
                p.drawText(QRectF(22, y, r.width() - 44, 22), Qt.AlignLeft | Qt.AlignVCenter,
                           pos.get("side", "-") + "  " + pos.get("symbol", "-") +
                           ("  " + str(pos.get("leverage")) + "x" if pos.get("leverage") else ""))
                line, good = pnl_line(pos)
                p.setFont(QFont("Segoe UI", 11))
                p.setPen(QPen(GOOD if good else BAD, 0))
                p.drawText(QRectF(22, y + 21, r.width() - 44, 20), Qt.AlignLeft | Qt.AlignVCenter, line)
                y += row_h
        if self.track:
            under = top + (46.0 * min(len(positions), max(1, int((bottom - top) // 46))) if positions else 30) + 18
            self.draw_track(p, QRectF(22, under, r.width() - 44, bottom - 8 - under))
        p.setPen(QPen(TEXT, 0))
        p.setFont(QFont("Segoe UI", 11))
        p.drawText(QRectF(22, r.height() - 36, r.width() - 40, 22), Qt.AlignLeft | Qt.AlignVCenter,
                   "Available " + str(d.get("balance", "-")) + " USDT")


class ListCard(Card):
    """A card with rows from the server."""
    TITLE, items = "", None

    def __init__(self, w, h):
        super().__init__(self.TITLE, w, h)

    def set_items(self, items):
        self.items = items
        self.update()


class ExamCard(ListCard):
    TITLE = "Upcoming exams"

    def body(self, p, r):
        if not self.items:
            return self.draw_empty(p, r, "No upcoming exams")
        row_h = (r.height() - 42) / 4.0
        rows = self.visible_rows(len(self.items), 4)
        self.draw_scrollbar(p, 40, row_h * 4, len(self.items), 4)
        y = 40
        for ex in (self.items[i] for i in rows):
            p.setFont(QFont("Segoe UI", 11))
            p.setPen(QPen(TEXT, 0))
            fm = p.fontMetrics()
            name = fm.elidedText(ex.get("name", "-"), Qt.ElideRight, int(r.width() - 170))
            p.drawText(QRectF(22, y, r.width() - 170, row_h), Qt.AlignLeft | Qt.AlignVCenter, name)
            days = ex.get("days", "?")
            cd = countdown(ex.get("ts")) or (str(days) + "d")
            soon = ex.get("ts") and ex["ts"] - time.time() < 3 * 86400
            p.setFont(QFont("Segoe UI Semibold", 11))
            p.setPen(QPen(ACCENT if soon else DIM, 0))
            p.drawText(QRectF(r.width() - 160, y, 138, row_h), Qt.AlignRight | Qt.AlignVCenter, cd)
            y += row_h


class LogCard(Card):
    """Conversation log: full messages, word-wrapped, newest at the bottom.
    Mouse wheel scrolls back through older messages; a new message jumps back to the bottom."""

    TOP = 40          # body starts under the title
    PAD = 14          # bottom padding
    GAP = 6           # space between messages

    def __init__(self, w, h, n=60, title="Recent"):
        super().__init__(title, w, h)
        self.items = deque(maxlen=n)
        self.scroll = 0.0         # pixels scrolled up from the bottom

    def push(self, text, at=None):
        ts = at or time.strftime("%H:%M")
        self.items.append(ts + "  " + " ".join(text.split()))
        if self.on_push and at is None:                           # said just now, no old line
            self.on_push(text)
        self.scroll = 0.0
        self.update()

    def wheelEvent(self, e):
        self.scroll = max(0.0, self.scroll + e.angleDelta().y() / 2.0)   # clamped again in paint
        self.update()
        e.accept()

    def body(self, p, r):
        if not self.items:
            return self.draw_empty(p, r, "Nothing yet")
        p.setFont(QFont("Segoe UI", 10.5))
        fm = p.fontMetrics()
        width = int(r.width() - 44)
        blocks = []
        for line in self.items:
            br = fm.boundingRect(0, 0, width, 10000, int(Qt.TextWordWrap), line)
            blocks.append((line, br.height()))
        total = sum(hh for _, hh in blocks) + self.GAP * (len(blocks) - 1)
        view_h = r.height() - self.TOP - self.PAD
        self.scroll = min(self.scroll, max(0.0, total - view_h))
        y = self.TOP + view_h - total + self.scroll   # bottom-aligned, shifted by the scroll
        p.save()
        p.setClipRect(QRectF(0, self.TOP - 2, r.width(), view_h + 4))
        last = self.items[-1]
        for line, hh in blocks:
            if y + hh >= self.TOP - 2 and y <= self.TOP + view_h:
                p.setPen(QPen(TEXT if line is last else DIM, 0))
                p.drawText(QRectF(22, y, width, hh), int(Qt.TextWordWrap) | int(Qt.AlignLeft), line)
            y += hh + self.GAP
        p.restore()
        if total > view_h:   # thin scroll indicator on the right
            bar_h = max(18.0, view_h * view_h / total)
            pos = (total - view_h - self.scroll) / (total - view_h)
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(col((200, 40, 40), 110)))
            p.drawRoundedRect(QRectF(r.width() - 10, self.TOP + pos * (view_h - bar_h), 3, bar_h), 1.5, 1.5)


class TaskCard(ListCard):
    TITLE = "Tasks"

    def body(self, p, r):
        if not self.items:
            return self.draw_empty(p, r, "No open tasks")
        row_h = (r.height() - 42) / 4.0
        rows = self.visible_rows(len(self.items), 4)
        self.draw_scrollbar(p, 40, row_h * 4, len(self.items), 4)
        y = 40
        for it in (self.items[i] for i in rows):
            done = bool(it.get("done"))
            dot_col = GOOD if done else ACCENT
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(dot_col))
            p.drawEllipse(QPointF(28, y + row_h / 2), 4.5, 4.5)
            p.setFont(QFont("Segoe UI", 11))
            p.setPen(QPen(DIM if done else TEXT, 0))
            fm = p.fontMetrics()
            cd = countdown(it.get("ts"))
            text_w = r.width() - (200 if cd else 60)
            text = fm.elidedText(it.get("text", "-"), Qt.ElideRight, int(text_w))
            p.drawText(QRectF(42, y, text_w, row_h), Qt.AlignLeft | Qt.AlignVCenter, text)
            if cd:
                soon = it["ts"] - time.time() < 3 * 86400
                p.setFont(QFont("Segoe UI Semibold", 11))
                p.setPen(QPen(ACCENT if soon else DIM, 0))
                p.drawText(QRectF(r.width() - 160, y, 138, row_h), Qt.AlignRight | Qt.AlignVCenter, cd)
            y += row_h


class MarketCard(ListCard):
    TITLE = "Market"

    def body(self, p, r):
        if not self.items:
            return self.draw_empty(p, r, "No market data")
        row_h = 34.0
        shown = max(1, int((r.height() - 48) // row_h))
        rows = self.visible_rows(len(self.items), shown)
        self.draw_scrollbar(p, 40, row_h * shown, len(self.items), shown)
        y = 40
        for it in (self.items[i] for i in rows):
            p.setFont(QFont("Segoe UI Semibold", 11))
            p.setPen(QPen(TEXT, 0))
            p.drawText(QRectF(22, y, r.width() * 0.4, row_h), Qt.AlignLeft | Qt.AlignVCenter,
                       it.get("symbol", "-"))
            p.setFont(QFont("Segoe UI", 11))
            p.drawText(QRectF(r.width() * 0.4, y, r.width() * 0.32, row_h), Qt.AlignLeft | Qt.AlignVCenter,
                       str(it.get("price", "-")))
            chg = it.get("change_pct", 0)
            if chg is None:            # e.g. BTC dominance: no daily change to show
                y += row_h
                continue
            sign = "+" if chg >= 0 else ""
            p.setFont(QFont("Segoe UI Semibold", 11))
            p.setPen(QPen(GOOD if chg >= 0 else BAD, 0))
            p.drawText(QRectF(r.width() - 86, y, 64, row_h), Qt.AlignRight | Qt.AlignVCenter,
                       sign + str(chg) + "%")
            y += row_h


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
    ROW_H = 190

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

        self.card_bingx = BingXCard(10, self.ROW_H)
        self.card_exam = ExamCard(10, self.ROW_H)
        self.log = LogCard(10, self.ROW_H)              # what was said, here and on WhatsApp
        self.notices = LogCard(10, 10, n=50, title="Notifications")   # WhatsApp alerts, under the JARVIS title
        self.card_tasks = TaskCard(10, self.ROW_H)
        self.card_market = MarketCard(10, self.ROW_H)
        self.bar = TextBar(self)

        self.cards = {"bingx": self.card_bingx, "exam": self.card_exam, "tasks": self.card_tasks, "market": self.card_market,
                      "log": self.log}

        self.t0 = self.last = time.time()
        self.t = 0.0
        self.level_s = 0.0
        self.cur = [list(c) for c in PALETTES["idle"]]
        self.wave_phase = [random.random() * 10 for _ in range(4)]
        self.stage, self.holo, self.sea = scene.Stage(), None, None       # what is shown, the points of light, the ground with its waves
        self.trial = 0.0
        self.free, self.laid, self.wire, self.wired = QRegion(), (None, []), 0.0, None
        self.spent, self.frames, self.told, self.slow, self.odd, self.inside = 0.0, 0, 0.0, 0, False, QRegion()
        self.log.on_push = lambda text: self.stage.note(text, time.time())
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

    # -- layout: Tasks | Exams | Recent in the bottom row, BingX and Market as tall panels left and right of the orb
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
            tall_h = 2 * self.ROW_H
            tall_y = y_bottom - self.GAP - tall_h
            for w in (self.card_tasks, self.card_exam, self.log):
                w.setParent(self)
                w.setFixedSize(int(col_w), self.ROW_H)
                w.show()
            self.card_tasks.move(self.MARGIN, y_bottom)
            self.card_exam.move(int(self.MARGIN + col_w + self.GAP), y_bottom)
            self.log.move(int(self.MARGIN + 2 * (col_w + self.GAP)), y_bottom)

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
            for w in (self.card_bingx, self.card_exam, self.log, self.card_tasks, self.card_market, self.notices):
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
        for card in (self.card_bingx, self.card_exam, self.card_tasks, self.card_market):
            card.offline = d is None
        self.card_bingx.set_data(d.get("bingx") if d else None)
        self.card_exam.set_items(d.get("exams") if d else None)
        self.card_tasks.set_items(get_tasks(d))
        self.card_market.set_items(d.get("market") if d else None)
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
            looked_at = busy or self.isActiveWindow()             # while he works in another window it moves on slowly
            wait = 250 if self.isMinimized() else 100 if st == "paused" and not busy else (16, 22, 33)[self.slow] if looked_at else 50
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
        self.holo, self.trial = Holo(graphics=not fell), 0.0 if fell else now + 6
        log("figure:", "drawn by the graphics card" if self.holo.ok else "Jarvis closed while it was tried, the old ball this time" if fell
            else "no graphics card for it, the old ball")

    def play(self, now, dt, ease):
        """The next frame of the full screen: only what moves is painted, the cards only when something in them changes."""
        began = time.perf_counter()
        s, ratio = self.stage, self.devicePixelRatioF()
        if self.holo is None:
            self.light_up(now)
        if self.trial and now > self.trial:
            self.trial = 0.0
            os.path.exists(TRIAL) and os.remove(TRIAL)
        if self.sea is None or self.sea.ratio != ratio:
            self.sea = Backdrop(self.width(), self.height(), ratio, self.wave_phase)
        self.odd = not self.odd
        if self.odd:
            self.sea.move(self.t)                                 # the waves are slow: every second frame is enough for them
        self.holo.go(s.figure, s.text)
        self.holo.step(dt, scene.MOODS.get(s.mood, .5), self.level_s)
        for name, card in self.cards.items():
            card.shine(float(name == s.card), float(bool(s.card) and name != s.card), float(s.mood == "warn" and name == s.card), ease)
        self.wired = self.cards.get(s.card, self.wired)
        self.wire += (bool(s.card) - self.wire) * ease
        self.update(self.free if self.odd else self.inside)
        self.spent += time.perf_counter() - began
        if now - self.told > 20:                                  # is it smooth on this laptop? If it takes too long, fewer frames
            if self.told and self.frames > 30:
                each = self.spent / self.frames * 1000
                self.slow = 2 if each > 20 else 1 if each > 12 else 0
                if now - self.t0 < 90 or each > 12:
                    log("screen: %.0f frames a second, %.1f ms of work for each" % (self.frames / (now - self.told), each))
            self.told, self.spent, self.frames = now, 0.0, 0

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
        p.setPen(QPen(TEXT, 0))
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
        light = self.holo.picture(r, self.t, self.cur, min(1.5, self.devicePixelRatioF()) if self.slow < 2 else 1.0) if self.holo else None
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
                p.setFont(words_font(size, marked))
                p.setPen(QPen(col(strong if marked else (255, 224, 216), 255 * a * fade), 0))
                p.drawText(QPointF(c.x() + x, y + size * (.95 + 1.28 * line) + 9 * (1 - a)), word)

    def draw_wire(self, p, g, c, r, m, colour):
        """A glow around the card he speaks about, and a line from it to the figure that never crosses the words."""
        for i in range(6):
            p.setPen(QPen(col(colour, 34 * self.wire * (1 - i / 6)), 3))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(g).adjusted(-1.5 - 3 * i, -1.5 - 3 * i, 1.5 + 3 * i, 1.5 + 3 * i), 19 + 3 * i, 19 + 3 * i)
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
