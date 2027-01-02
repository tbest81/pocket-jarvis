"""The boxes of the full-screen window: his day, the exams, the tasks and the notifications (the money and the prices: charts.py). Each
paints itself only when something in it changes. jarvis_hud.py puts them in their places and lights the one Jarvis speaks about."""
import re
import time
from collections import deque

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QWidget

from common import log

RED, HOT = (255, 24, 24), (255, 70, 56)
INK, DIM = QColor(255, 224, 216), QColor(192, 122, 116)
GOOD, BAD = QColor(120, 220, 130), QColor(240, 80, 64)                      # up and down, readable in a red theme too
SIDE, TOP = 18, 40                                                         # the margin left and right, and where the rows begin
GROW = 2.0                                                                 # seconds in which lines and bars grow the first time
_faces = {}


def col(rgb, a):
    return QColor(int(rgb[0]), int(rgb[1]), int(rgb[2]), int(max(0, min(255, a))))


def face(size, bold=False):
    if (size, bold) not in _faces:
        f = QFont("Segoe UI Semibold" if bold else "Segoe UI")
        f.setPixelSize(size)
        _faces[size, bold] = f
    return _faces[size, bold]


def wide(text, size, bold=False):
    return QFontMetricsF(face(size, bold)).horizontalAdvance(text)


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


def number(v):
    """The number in "1,128.40 USDT", or None."""
    m = re.search(r"-?\d[\d,]*(?:\.\d+)?", str(v if v is not None else ""))
    return float(m.group().replace(",", "")) if m else None


class Card(QWidget):
    """A dark panel with a title and rows. lit and back (0..1): Jarvis speaks about it, or about another one."""
    TITLE = ""
    offline, lit, back, amber, born, first, failed = False, 0.0, 0.0, 0.0, 0.0, 0, ""

    def __init__(self):
        super().__init__()
        self.items, self.shown = None, 1
        self.setAttribute(Qt.WA_TranslucentBackground)

    def set_items(self, items):
        if items and not self.born:
            self.born = time.time()
        self.items = items
        self.update()

    def grown(self):
        """0..1 while what is in it is drawn for the first time."""
        e = min(1.0, (time.time() - self.born) / GROW) if self.born else 1.0
        return 1 - (1 - e) ** 4

    def shine(self, lit, back, amber, ease):
        """Moves towards being lit or standing back; painted again only while that changes, or while it grows."""
        old = self.lit, self.back, self.amber
        self.lit, self.back, self.amber = (a + (b - a) * ease if abs(b - a) > .004 else b for a, b in zip(old, (lit, back, amber)))
        if (self.lit, self.back, self.amber) != old or self.born and time.time() - self.born < GROW + .1:
            self.update()

    # -- painting
    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h, g = self.width(), self.height(), self.lit
        edge = (255, 24 + 130 * self.amber, 24 + 22 * self.amber)
        box = QRectF(.7, .7, w - 1.4, h - 1.4)
        p.setPen(QPen(col(edge, 58 + 197 * g), 1 + .5 * g))
        p.setBrush(QColor(int(15 + 14 * g), int(7 + 2 * g), int(8 + 3 * g), 244))
        p.drawRoundedRect(box, 11, 11)
        if g > .02:                                               # the light falls into it from its edge
            p.setBrush(Qt.NoBrush)
            for i in range(9):
                p.setPen(QPen(col(edge, 15 * g * (1 - i / 9)), 2.5))
                d = 1.5 + 2.2 * i
                p.drawRoundedRect(box.adjusted(d, d, -d, -d), max(2, 10 - i), max(2, 10 - i))
        self.write(p, self.TITLE, SIDE, 13, w - 2 * SIDE, 20, 13, INK if g > .5 else DIM, bold=True)
        if self.items:
            try:
                self.body(p, w, h)
            except Exception as e:                                # a number nobody has thought of must not spoil the window (31 Dec)
                if repr(e) != self.failed:
                    self.failed = repr(e)
                    log("box %s: %r" % (self.TITLE, e))
        else:
            self.write(p, "Server unreachable" if self.offline else self.EMPTY, SIDE, TOP, w - 2 * SIDE, 26, 15, DIM)
        if self.back > .01:                                       # another card is spoken about: this one steps back
            p.setClipping(False)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(6, 3, 4, int(152 * self.back)))
            p.drawRoundedRect(QRectF(0, 0, w, h), 12, 12)
        p.end()

    EMPTY = "Nothing yet"

    def write(self, p, text, x, y, w, h, size, colour, right=False, bold=False):
        """One line of text, shortened when it does not fit."""
        f = face(size, bold)
        p.setFont(f)
        p.setPen(QPen(colour, 0))
        m = QFontMetricsF(f)
        if m.horizontalAdvance(text) > w:
            text = m.elidedText(text, Qt.ElideRight, w)
        p.drawText(QRectF(x, y, w, h), (Qt.AlignRight if right else Qt.AlignLeft) | Qt.AlignVCenter | Qt.TextDontClip, text)

    def rows(self, p, top, high):
        """(row, y) for the rows that fit from top down, with a fine line between them; the wheel shows the others."""
        n = len(self.items)
        self.shown = max(1, int((self.height() - top - 8 + .5) // high))
        self.first = max(0, min(self.first, n - self.shown))
        for i, item in enumerate(self.items[self.first:self.first + self.shown]):
            y = top + i * high
            if i:
                p.setPen(QPen(col(RED, 24), 1))
                p.drawLine(QPointF(SIDE, y), QPointF(self.width() - SIDE, y))
            yield item, y
        if n > self.shown:                                        # how far down it is
            view = high * self.shown
            bar = max(18.0, view * self.shown / n)
            p.setPen(Qt.NoPen)
            p.setBrush(col(RED, 90))
            p.drawRoundedRect(QRectF(self.width() - 8, top + (view - bar) * self.first / (n - self.shown), 3, bar), 1.5, 1.5)

    def wheelEvent(self, e):
        self.first = max(0, self.first + (-1 if e.angleDelta().y() > 0 else 1))       # held against the end when it is painted
        self.update()
        e.accept()


class DayCard(Card):
    """What Jarvis knows of his day. The rows come from the server, so new ones need nothing here."""
    TITLE, HIGH = "Today", 34

    def body(self, p, w, h):
        """A full day moves together, so that he sees all of it without the wheel."""
        high = max(19, min(self.HIGH, int((h - TOP - 6) / len(self.items))))
        size, room = 15 if high > 28 else 14 if high > 24 else 13 if high > 20 else 12, w - 2 * SIDE - 12
        while size > 11 and any(wide(n, size) + wide(v, size) > room for n, v in self.items if wide(v, size) < .6 * room):
            size -= 1                                            # "Laptop since 11:05" is read whole; a long shopping list may be cut
        for (name, value), y in self.rows(p, TOP - 2, high):
            room = min(wide(value, size) + 2, (w - 2 * SIDE) * .68)
            self.write(p, value, w - SIDE - room, y, room, high, size, INK, right=True)
            self.write(p, name, SIDE, y, w - 2 * SIDE - room - 10, high, size, DIM)


class ExamCard(Card):
    TITLE, EMPTY, HIGH, MONTH = "Exams", "No exams ahead", 43, 30

    def body(self, p, w, h):
        """A name, the time left, and a bar that fills up during the last month."""
        grown = self.grown()
        for ex, y in self.rows(p, TOP - 4, self.HIGH):
            left = countdown(ex.get("ts")) or "%s days" % ex.get("days", "?")
            days = (ex["ts"] - time.time()) / 86400 if ex.get("ts") else number(ex.get("days")) or 0
            soon = days < 3
            self.write(p, left, w - SIDE - 130, y + 2, 130, 28, 15, col(HOT, 255) if soon else INK, right=True, bold=soon)
            self.write(p, str(ex.get("name", "-")), SIDE, y + 2, w - 2 * SIDE - wide(left, 15, soon) - 14, 28, 15, INK)
            bar = QRectF(SIDE, y + 32, w - 2 * SIDE, 4)
            p.setPen(Qt.NoPen)
            p.setBrush(col(RED, 31))
            p.drawRoundedRect(bar, 2, 2)
            bar.setWidth(max(4.0, bar.width() * max(.02, min(1, 1 - days / self.MONTH)) * grown))
            fill = QLinearGradient(bar.left(), 0, bar.right(), 0)
            fill.setColorAt(0, QColor(138, 10, 10))
            fill.setColorAt(1, col(HOT, 255))
            p.setBrush(fill)
            p.drawRoundedRect(bar, 2, 2)


class TaskCard(Card):
    TITLE, EMPTY, HIGH = "Tasks", "No open tasks", 34

    def body(self, p, w, h):
        for it, y in self.rows(p, TOP - 2, self.HIGH):
            left = countdown(it.get("ts")) or ""
            soon = bool(left) and it["ts"] - time.time() < 3 * 86400
            p.setPen(Qt.NoPen)
            p.setBrush(GOOD if it.get("done") else col(HOT, 255))
            p.drawEllipse(QPointF(SIDE + 4, y + self.HIGH / 2 + 1), 3.5, 3.5)
            self.write(p, left, w - SIDE - 130, y, 130, self.HIGH, 15, col(HOT, 255) if soon else DIM, right=True, bold=soon)
            room = w - 2 * SIDE - 18 - (wide(left, 15, soon) + 14 if left else 0)
            self.write(p, str(it.get("text", "-")), SIDE + 18, y, room, self.HIGH, 15, DIM if it.get("done") else INK)


class NoteCard(Card):
    """The notifications, whole and the newest on top; the wheel goes back to the older ones."""
    TITLE, on_push = "Notifications", None

    def __init__(self, n=50):
        super().__init__()
        self.items, self.scroll = deque(maxlen=n), 0.0

    def push(self, text, at=None):
        text = " ".join(text.split())
        self.items.append((at or time.strftime("%H:%M")) + "  " + text)
        if at is None:                                            # just now, no old one: it slides in
            self.born = time.time()
            self.on_push and self.on_push(text)
        self.scroll = 0.0
        self.update()

    def wheelEvent(self, e):
        self.scroll = max(0.0, self.scroll - e.angleDelta().y() / 2.0)
        self.update()
        e.accept()

    def body(self, p, w, h):
        m, wide_, new = QFontMetricsF(face(14)), w - 2 * SIDE - 48, 1 - self.grown()
        rows = [(line, m.boundingRect(QRectF(0, 0, wide_, 9999), Qt.TextWordWrap, line.split("  ", 1)[1]).height())
                for line in reversed(self.items)]
        room, total = h - TOP - 8, sum(x + 8 for _, x in rows)
        self.scroll = min(self.scroll, max(0.0, total - room))
        p.setClipRect(QRectF(0, TOP - 4, w, room + 6))
        p.setFont(face(14))
        y = TOP - self.scroll - (rows[0][1] + 8) * new
        for i, (line, high) in enumerate(rows):
            if y + high > TOP - 8 and y < h:
                at, text = line.split("  ", 1)
                strong = 1 - new if not i else 1.0
                p.setPen(QPen(col((192, 122, 116), 255 * strong), 0))
                p.drawText(QRectF(SIDE, y, 46, high), Qt.AlignLeft | Qt.AlignTop, at.split(" ")[0])          # the day, for an old one
                p.setPen(QPen(col((255, 224, 216) if not i else (214, 160, 152), 255 * strong), 0))
                p.drawText(QRectF(SIDE + 48, y, wide_, high + 4), int(Qt.AlignLeft | Qt.TextWordWrap), text)
            y += high + 8
        if y > h - 2:                                             # there are more: the last one fades away instead of being cut off
            fade = QLinearGradient(0, h - 34, 0, h - 5)
            fade.setColorAt(0, QColor(15, 7, 8, 0))
            fade.setColorAt(1, QColor(15, 7, 8, 255))
            p.fillRect(QRectF(3, h - 34, w - 6, 31), fade)
        p.setClipping(False)
