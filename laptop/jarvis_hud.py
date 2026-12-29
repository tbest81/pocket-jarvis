import sys
import os
import json
import math
import time
import random
from collections import deque
from PySide6.QtCore import Qt, QTimer, QPointF, QRectF
from PySide6.QtGui import (QKeySequence, QPixmap, QPainter, QColor, QRadialGradient, QLinearGradient,
                            QPen, QBrush, QGuiApplication, QPainterPath, QFont)
from PySide6.QtWidgets import QApplication, QWidget, QMenu, QLineEdit

import talk

DATA = os.path.join(os.path.expanduser("~"), "jarvis-data")
HUD_FILE = os.path.join(DATA, "hud_state.json")
BASE = 200.0           # mini-mode window size (small corner orb)
BARS = 48

# Vivid, saturated true red -- not muddy/brownish, not pastel. A solid black
# backdrop (below) is what makes it read as "alive" rather than washed out.
# Each state gets a visibly different hue within the same red family, so a
# glance at the orb tells you the state, not just a uniform color swap.
# No state is allowed to drift toward amber/yellow -- every palette stays in
# the red/pink/wine family so the HUD always reads as "red", just a
# different shade per state.
PALETTES = {
    "idle": ((235, 18, 32), (78, 6, 10), (255, 70, 56)),           # vivid true red
    "listening": ((255, 20, 92), (112, 8, 36), (255, 64, 114)),    # pink-red alert
    "thinking": ((205, 24, 110), (90, 10, 48), (235, 60, 150)),    # wine/magenta-red
    "speaking": ((240, 40, 40), (150, 24, 24), (255, 90, 70)),     # hot coral-red (not orange/yellow)
    "paused": ((102, 40, 40), (54, 22, 22), (132, 64, 58)),
}
BG = QColor(6, 3, 4, 255)          # fully opaque, near-black
PANEL_BG = QColor(16, 7, 8, 244)   # slightly lighter panel fill, near-opaque
LINE = QColor(255, 24, 24, 170)    # hairline accents -- pure, vivid red
ACCENT = QColor(255, 16, 16, 255)  # pure vivid red (not muted/brownish)
TEXT = QColor(255, 224, 216)
DIM = QColor(176, 96, 92)
GOOD = QColor(120, 220, 130)       # PnL up -- kept readable even in a red theme
BAD = QColor(240, 80, 64)          # PnL down


def col(rgb, a):
    return QColor(int(rgb[0]), int(rgb[1]), int(rgb[2]), int(max(0, min(255, a))))


# ---------------------------------------------------------------------------
# Live data from the server's /status endpoint (same SSH tunnel/port as the
# existing /ask endpoint -- see jarvis_app.py's API constant). One HTTP call
# per refresh tick feeds all three live cards; tasks/reminders aren't wired
# on the server side yet, so that one stays a placeholder.
# ---------------------------------------------------------------------------

STATUS_URL = "http://127.0.0.1:8765/status"


def fetch_status():
    """{'bingx': {...}|None, 'exams': [...]|None, 'market': [...]|None} or None
    if the server/tunnel isn't reachable."""
    try:
        import urllib.request
        with urllib.request.urlopen(STATUS_URL, timeout=4) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def get_tasks(d):
    """Return a list of up to 4 {'text':str, 'done':bool}, or None.
    Fed by the same /status payload as BingX/exams/market -- server splits
    school_dates.json entries into real exams vs. everything else (errands,
    appointments) and sends the "everything else" bucket as 'tasks'."""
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


def empty_text(card, msg):
    return "Server unreachable" if getattr(card, "offline", False) else msg


class Card(QWidget):
    """A rounded, near-opaque bottom-row panel: a title and a body painted by
    a subclass-supplied draw function, so BingX/exam/log share one footprint."""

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

    def draw_header(self, p, r):
        path = QPainterPath()
        path.addRoundedRect(r, 18, 18)
        p.setPen(QPen(LINE, 1.3))
        p.setBrush(QBrush(PANEL_BG))
        p.drawPath(path)
        accent = QPainterPath()
        accent.addRoundedRect(QRectF(0, 10, 4, r.height() - 20), 2, 2)
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(ACCENT))
        p.drawPath(accent)
        f = QFont("Segoe UI Semibold", 10)
        f.setCapitalization(QFont.AllUppercase)
        f.setLetterSpacing(QFont.PercentageSpacing, 120)
        p.setPen(QPen(DIM, 0))
        p.setFont(f)
        p.drawText(QRectF(22, 12, r.width() - 40, 20), Qt.AlignLeft | Qt.AlignVCenter, self.title)


class BingXCard(Card):
    def __init__(self, w, h):
        super().__init__("BingX", w, h)
        self.data = None

    def set_data(self, d):
        self.data = d
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0, 0, self.width(), self.height())
        self.draw_header(p, r)
        d = self.data
        if not d:
            p.setPen(QPen(DIM, 0))
            p.setFont(QFont("Segoe UI", 12))
            p.drawText(QRectF(22, 42, r.width() - 40, 24), Qt.AlignLeft | Qt.AlignVCenter,
                       empty_text(self, "No BingX data"))
            return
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
        p.setPen(QPen(TEXT, 0))
        p.setFont(QFont("Segoe UI", 11))
        p.drawText(QRectF(22, r.height() - 36, r.width() - 40, 22), Qt.AlignLeft | Qt.AlignVCenter,
                   "Available " + str(d.get("balance", "-")) + " USDT")


class ExamCard(Card):
    def __init__(self, w, h):
        super().__init__("Upcoming exams", w, h)
        self.items = None

    def set_items(self, items):
        self.items = items
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0, 0, self.width(), self.height())
        self.draw_header(p, r)
        if not self.items:
            p.setPen(QPen(DIM, 0))
            p.setFont(QFont("Segoe UI", 12))
            p.drawText(QRectF(22, 42, r.width() - 40, 24), Qt.AlignLeft | Qt.AlignVCenter,
                       empty_text(self, "No upcoming exams"))
            return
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
        self.scroll = 0.0
        self.update()

    def wheelEvent(self, e):
        self.scroll = max(0.0, self.scroll + e.angleDelta().y() / 2.0)   # clamped again in paint
        self.update()
        e.accept()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0, 0, self.width(), self.height())
        self.draw_header(p, r)
        if not self.items:
            p.setPen(QPen(DIM, 0))
            p.setFont(QFont("Segoe UI", 12))
            p.drawText(QRectF(22, 42, r.width() - 40, 24), Qt.AlignLeft | Qt.AlignVCenter, "Nothing yet")
            return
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


class TaskCard(Card):
    """Reminders & tasks -- a small todo list fed by the server's existing
    list_tasks/list_reminders tools."""

    def __init__(self, w, h):
        super().__init__("Tasks", w, h)
        self.items = None

    def set_items(self, items):
        self.items = items
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0, 0, self.width(), self.height())
        self.draw_header(p, r)
        if not self.items:
            p.setPen(QPen(DIM, 0))
            p.setFont(QFont("Segoe UI", 12))
            p.drawText(QRectF(22, 42, r.width() - 40, 24), Qt.AlignLeft | Qt.AlignVCenter,
                       empty_text(self, "No open tasks"))
            return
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


class MarketCard(Card):
    """Crypto/market snapshot -- fed by the server's existing get_crypto_price
    / news_markets tools."""

    def __init__(self, w, h):
        super().__init__("Market", w, h)
        self.items = None

    def set_items(self, items):
        self.items = items
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0, 0, self.width(), self.height())
        self.draw_header(p, r)
        if not self.items:
            p.setPen(QPen(DIM, 0))
            p.setFont(QFont("Segoe UI", 12))
            p.drawText(QRectF(22, 42, r.width() - 40, 24), Qt.AlignLeft | Qt.AlignVCenter,
                       empty_text(self, "No market data"))
            return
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
    """Full-screen crimson HUD (default) with a minimize mode that shrinks to
    a small always-on-top orb. Same public surface the Controller/Bubble code
    already expects from jarvis_orb.Orb (geometry(), show(), the right-click
    menu actions), so it drops into jarvis_app.py in place of Orb()."""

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
        self.log = LogCard(10, self.ROW_H)
        self.notices = LogCard(10, 10, n=50, title="Notifications")   # WhatsApp alerts, under the JARVIS title
        self.card_tasks = TaskCard(10, self.ROW_H)      # top row, above BingX
        self.card_market = MarketCard(10, self.ROW_H)   # top row, above Log
        self.bar = TextBar(self)

        self.t0 = time.time()
        self.t = 0.0
        self.level_s = 0.0
        self.cur = [list(c) for c in PALETTES["idle"]]
        self.bar_val = [0.0] * BARS
        self.bar_tgt = [0.0] * BARS
        self.bar_next = [0.0] * BARS
        self.wave_phase = [random.random() * 10 for _ in range(5)]

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(40)

        self.data_timer = QTimer(self)
        self.data_timer.timeout.connect(self.refresh_data)
        self.data_timer.start(300)   # applies the latest data fetched by the 2 s poller thread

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

    # -- layout: orb stays on top, 3 equal-size cards in a bottom row, plus a
    # second row of 2 cards above the left and right bottom cards ------------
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
        self._bg_cache = None
        self._wave_cache = None
        if self.mode == "full":
            self.resize(sg.width(), sg.height())
            self.move(sg.left(), sg.top())
            col_w = (self.width() - 2 * self.MARGIN - 2 * self.GAP) / 3.0
            y_bottom = self.height() - self.ROW_H - self.MARGIN   # bottom row's own y
            y_top = y_bottom - self.GAP - self.ROW_H             # old top-row y (bottom edge = y_top+ROW_H)
            tall_h = 2 * self.ROW_H                               # tall card is ~2x a normal row
            tall_y = y_top + self.ROW_H - tall_h                  # SAME bottom edge as before, extends upward only

            # bottom row: Tasks | Exam | Log, all normal height -- untouched,
            # stays fully separate from the tall side cards (the GAP between
            # y_top+ROW_H and y_bottom is preserved, so nothing overlaps).
            for w in (self.card_tasks, self.card_exam, self.log):
                w.setParent(self)
                w.setFixedSize(int(col_w), self.ROW_H)
                w.show()
            self.card_tasks.move(self.MARGIN, y_bottom)
            self.card_exam.move(int(self.MARGIN + col_w + self.GAP), y_bottom)
            self.log.move(int(self.MARGIN + 2 * (col_w + self.GAP)), y_bottom)

            # BingX (left) and Market (right): tall side panels flanking the
            # orb, anchored to the same bottom edge the old top-row cards had
            # and reaching further UP from there -- never down into the
            # bottom row's space.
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
        if was_visible:
            self.show()  # re-apply the new window flags on Windows
        self.save_settings()
        self.update()

    def toggle_mode(self):
        self.mode = "mini" if self.mode == "full" else "full"
        self.apply_mode()

    # -- live data ---------------------------------------------------------
    def _poll_loop(self):
        """Background thread: fetch /status every 2 s so the GUI never waits on the network."""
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
        self.t = time.time() - self.t0
        target = float(self.ctl.state.get("level", 0.0))
        self.level_s += (target - self.level_s) * 0.3
        st = self.ctl.state.get("ui", "idle")
        pal = PALETTES.get(st, PALETTES["idle"])
        for i in range(3):
            for j in range(3):
                self.cur[i][j] += (pal[i][j] - self.cur[i][j]) * 0.08
        for i in range(BARS):
            if st == "listening":
                if self.t >= self.bar_next[i]:
                    self.bar_tgt[i] = (0.10 + 0.90 * random.random()) * (0.15 + 0.85 * self.level_s)
                    self.bar_next[i] = self.t + 0.06 + random.random() * 0.12
                v = self.bar_val[i]
                tg = self.bar_tgt[i]
                self.bar_val[i] = v + (tg - v) * (0.5 if tg > v else 0.14)
            else:
                self.bar_val[i] *= 0.75
        interval = 200 if st == "paused" else (50 if st == "idle" else 33)
        if self.timer.interval() != interval:
            self.timer.setInterval(interval)
        self.update()

    def _rows_height(self):
        return 2 * self.ROW_H + self.GAP  # vertical span reserved for the card area overall

    def orb_center(self):
        if self.mode == "full":
            top_zone = self.height() - self._rows_height() - self.MARGIN * 2
            return QPointF(self.width() / 2, top_zone * 0.46 + 60)
        return QPointF(self.width() / 2, self.height() / 2)

    def orb_radius(self):
        if self.mode == "full":
            top_zone = self.height() - self._rows_height() - self.MARGIN * 2
            return min(top_zone * 0.30, self.width() * 0.11)
        return self.width() * 0.40

    def draw_bg_waves(self, p):
        """A few wide, wavy horizontal lines drifting across the background.
        Each is ONE continuous path (so no segment joints/round-cap "dots"),
        stroked with a QLinearGradient brush so the opacity itself flows
        along the line instead of being a flat, uniform stroke."""
        n = 4
        for i in range(n):
            y0 = self.height() * (0.14 + 0.72 * i / (n - 1))
            phase = self.wave_phase[i]
            speed = 0.13 + 0.04 * i
            amp = 26 + 10 * (i % 3)
            path = QPainterPath()
            steps = 60
            for s in range(steps + 1):
                x = self.width() * s / steps
                y = y0 + math.sin(x * 0.0040 + self.t * speed + phase) * amp \
                    + math.sin(x * 0.009 - self.t * speed * 1.4 + phase * 1.7) * amp * 0.3
                if s == 0:
                    path.moveTo(x, y)
                else:
                    path.lineTo(x, y)

            grad = QLinearGradient(0.0, y0, float(self.width()), y0)
            flow = self.t * speed * 1.3 + phase
            stops = 10
            for k in range(stops + 1):
                pos = k / stops
                pulse = 0.5 + 0.5 * math.sin(pos * 2 * math.pi * 1.4 - flow)
                a = 55 * (0.25 + 0.9 * pulse)
                grad.setColorAt(pos, QColor(226, 32, 32, int(max(0, min(255, a)))))
            pen = QPen(QBrush(grad), 3.6)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)

    def _background(self):
        """Solid bg + ambient red glow never change -> render once per size."""
        if self._bg_cache is None or self._bg_cache.size() != self.size():
            pm = QPixmap(self.size())
            pm.fill(BG)
            q = QPainter(pm)
            amb = QRadialGradient(QPointF(self.width() / 2, self.height() * 0.4), self.width() * 0.5)
            amb.setColorAt(0.0, QColor(160, 10, 10, 70))
            amb.setColorAt(0.6, QColor(120, 8, 8, 28))
            amb.setColorAt(1.0, QColor(0, 0, 0, 0))
            q.setPen(Qt.NoPen)
            q.setBrush(QBrush(amb))
            q.drawRect(pm.rect())
            q.end()
            self._bg_cache = pm
        return self._bg_cache

    def _waves(self):
        """Background waves move slowly, so redraw them ~8x/s instead of every frame."""
        now = time.time()
        if (self._wave_cache is None or self._wave_cache.size() != self.size()
                or now - self._wave_t > 0.12):
            pm = QPixmap(self.size())
            pm.fill(Qt.transparent)
            q = QPainter(pm)
            q.setRenderHint(QPainter.Antialiasing)
            self.draw_bg_waves(q)
            q.end()
            self._wave_cache = pm
            self._wave_t = now
        return self._wave_cache

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if self.mode == "full":
            p.drawPixmap(0, 0, self._background())
            p.drawPixmap(0, 0, self._waves())
        if self.mode == "full":
            f = QFont("Segoe UI Variable Display Semibold", 16)
            if f.family() != "Segoe UI Variable Display Semibold":
                f = QFont("Segoe UI Semibold", 16)  # fallback if that family isn't installed
            f.setCapitalization(QFont.AllUppercase)
            f.setLetterSpacing(QFont.PercentageSpacing, 130)
            p.setFont(f)
            p.setPen(QPen(TEXT, 0))
            p.drawText(QRectF(48, 20, 400, 30), Qt.AlignLeft | Qt.AlignVCenter, "JARVIS")
            fd = QFont("Segoe UI", 11)
            p.setFont(fd)
            p.setPen(QPen(DIM, 0))
            p.drawText(QRectF(self.width() - 340, 22, 292, 26),
                       Qt.AlignRight | Qt.AlignVCenter, time.strftime("%H:%M:%S  %a %d %b"))
            st = self.ctl.state.get("ui", "idle")
            p.setPen(QPen(col(PALETTES.get(st, PALETTES["idle"])[0], 255), 0))
            fst = QFont("Segoe UI Semibold", 10)
            fst.setCapitalization(QFont.AllUppercase)
            fst.setLetterSpacing(QFont.PercentageSpacing, 130)
            p.setFont(fst)
            c = self.orb_center()
            R = self.orb_radius()
            p.drawText(QRectF(c.x() - 100, c.y() + R + 28, 200, 22), Qt.AlignCenter, st)

        c = self.orb_center()
        R = self.orb_radius()
        t = self.t
        lvl = self.level_s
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
        # (the soft outer halo that used to sit here -- a wide radial glow
        # beyond the sphere's own edge -- is removed per feedback: it read
        # as a "cloud" floating around the orb. Just the sphere itself now.)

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
        # Orbiting color blobs, bigger again -- but drawn with ADDITIVE
        # blending (Plus) instead of normal alpha-over-alpha compositing.
        # A plain translucent circle always has a geometric edge where
        # "inside, blended with what's behind" meets "outside, not drawn at
        # all", and overlapping such edges is what read as rings. Additive
        # blending has no such edge: two soft glows just add light where
        # they overlap, like real light sources, so nothing outlines them.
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

        # No ring, outline, comet or spoke of any kind around or inside the
        # orb, in ANY state. The only motion is the soft blended color body
        # + the orbiting color blobs drawn above (p.restore()) -- that's it.

        # (the mic-level "spoke" lines that used to radiate inside the
        # sphere here are removed per feedback -- the orbiting color blobs
        # drawn above are the only motion inside the orb now.)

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
        a2 = m.addAction("Type a command")
        a3 = m.addAction("Expand to full HUD" if self.mode == "mini" else "Minimize to orb")
        a4 = m.addAction("Quit")
        act = m.exec(pos)
        if act == a1:
            self.ctl.on_toggle_listening()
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
