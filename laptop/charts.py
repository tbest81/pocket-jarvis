"""The two boxes with lines: BingX (what he has, how it went, his trades) and Market."""
import time
from collections import deque

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QLinearGradient, QPainterPath, QPen

from cards import BAD, DIM, GOOD, HOT, INK, RED, SIDE, TOP, Card, col, number, wide


def pnl_line(pos):
    """The result of a position in dollars and in percent, and whether it is a gain. (It once showed "+0 USDT (+-0.5%)".)"""
    pnl, pct = round(pos.get("pnl") or 0, 2) + 0.0, round(pos.get("pnl_pct") or 0, 1) + 0.0
    return "%+.2f $" % pnl, "%+.1f%%" % pct, (pnl or pct) >= 0


def draw_line(p, points, width, colour, part=1.0, under=None):
    """A line through these places, as far as it has grown; under: the height down to which it glows."""
    if len(points) < 2:
        return
    path, last = QPainterPath(points[0]), points[0].x() + (points[-1].x() - points[0].x()) * part
    end = points[0]
    for a, b in zip(points, points[1:]):
        if b.x() > last:
            u = (last - a.x()) / max(1e-6, b.x() - a.x())
            end = QPointF(last, a.y() + (b.y() - a.y()) * u)
            path.lineTo(end)
            break
        path.lineTo(b)
        end = b
    if under is not None:
        glow = QPainterPath(path)
        glow.lineTo(end.x(), under)
        glow.lineTo(points[0].x(), under)
        fill = QLinearGradient(0, min(q.y() for q in points), 0, under)
        fill.setColorAt(0, col(RED, 74))
        fill.setColorAt(1, col(RED, 0))
        p.fillPath(glow, fill)
    p.setPen(QPen(colour, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    p.drawPath(path)
    return end


class MoneyCard(Card):
    """BingX: what he has, how it went, and every open trade."""
    TITLE, EMPTY = "BingX", "No BingX data"

    def __init__(self):
        super().__init__()
        self.value, self.course, self.track = None, [], deque(maxlen=400)

    def set_data(self, d, course=None):
        """d: the account; course: [[time, dollars], ...] of the last week. What happens while the window is open is added to it."""
        v, now = number((d or {}).get("equity")), time.time()
        if v is not None and (not self.track or now - self.track[-1][0] >= 10):
            self.track.append((now, v))
        self.course = course or []
        self.set_items([d] if d else None)

    def step(self, ease):
        """The big number runs to its new value instead of jumping."""
        v = number((self.items or [{}])[0].get("equity"))
        if v is not None and v != self.value:
            self.value = v if self.value is None or abs(v - self.value) < .006 else self.value + (v - self.value) * ease
            self.update()

    def body(self, p, w, h):
        d, grown = self.items[0], self.grown()
        value = "$" + "{:,.2f}".format((self.value if self.value is not None else number(d.get("equity")) or 0) * min(1, .9 + .1 * grown))
        self.write(p, value, SIDE, 36, w - 2 * SIDE, 48, 38, INK, bold=True)
        free = number(d.get("balance"))
        if free is not None:
            self.write(p, "$%s free" % "{:,.2f}".format(free), SIDE, 13, w - 2 * SIDE, 20, 13, DIM, right=True)
        trades = d.get("positions") or []
        high = 36
        most = max(1, min(4, int((h - 190) // high)))
        self.first = max(0, min(self.first, len(trades) - most))
        seen = trades[self.first:self.first + most]
        top = h - 10 - high * max(1, len(seen))
        self.draw_course(p, QRectF(SIDE, 92, w - 2 * SIDE, top - 14 - 92), grown)
        if not seen:
            self.write(p, "No open trade", SIDE, top, w - 2 * SIDE, high, 15, DIM)
        for i, t in enumerate(seen):
            y = top + i * high
            if i:
                p.setPen(QPen(col(RED, 24), 1))
                p.drawLine(QPointF(SIDE, y), QPointF(w - SIDE, y))
            coin = str(t.get("symbol", "-")).split("-")[0]
            self.write(p, coin, SIDE, y, w * .4, high, 15, INK, bold=True)
            how = str(t.get("side", "")).lower() + (" %sx" % t["leverage"] if t.get("leverage") else "")
            self.write(p, how, SIDE + wide(coin, 15, True) + 8, y, w * .4, high, 15, DIM)
            money, part, good = pnl_line(t)
            self.write(p, part, w - SIDE - 72, y, 72, high, 15, GOOD if good else BAD, right=True, bold=True)
            self.write(p, money, w - SIDE - 170, y, 88, high, 15, GOOD if good else BAD, right=True)
        if len(trades) > most:
            self.write(p, "%d of %d" % (self.first + most, len(trades)), SIDE, top - 22, w - 2 * SIDE, 18, 12, DIM, right=True)

    def draw_course(self, p, box, grown):
        """How the money went: the last week, or as long as is known."""
        rows = [r for r in self.course if not self.track or r[0] < self.track[0][0]] + list(self.track)
        if box.height() < 40 or len(rows) < 2 or rows[-1][0] - rows[0][0] < 60:
            return
        low, high = min(v for _, v in rows), max(v for _, v in rows)
        span = max(high - low, high * .004)                       # a day without a trade is a calm line, not a mountain of cents
        t0, t1, mid = rows[0][0], rows[-1][0], (low + high) / 2
        spots = [QPointF(box.left() + box.width() * (t - t0) / (t1 - t0), box.center().y() - (v - mid) / span * box.height() * .8)
                 for t, v in rows]
        end = draw_line(p, spots, 2, col(HOT, 255), grown, box.bottom() + 6)
        p.setPen(Qt.NoPen)
        for r, a in ((9, 38), (6, 70), (3, 255)):
            p.setBrush(col((255, 217, 208) if r == 3 else HOT, a))
            p.drawEllipse(end, r, r)
        hours = (t1 - t0) / 3600
        gone = rows[-1][1] - rows[0][1]
        if hours >= 1:
            far = "%d days" % round(hours / 24) if hours >= 36 else "%d h" % round(hours)
            self.write(p, "%+.2f $ in %s" % (gone if abs(gone) >= .005 else 0, far), box.left(), box.top() - 34, box.width(), 18, 13,
                       DIM if abs(gone) < .005 else GOOD if gone > 0 else BAD, right=True)


class MarketCard(Card):
    TITLE, EMPTY, HIGH = "Market", "No market data", 47

    def __init__(self):
        super().__init__()
        self.lines = {}

    def body(self, p, w, h):
        grown = self.grown()
        for it, y in self.rows(p, TOP, self.HIGH):
            name, chg = str(it.get("symbol", "-")), it.get("change_pct")
            self.write(p, name, SIDE, y, 78, self.HIGH, 15, INK, bold=True)
            line = self.lines.get(name) or []
            left, right = SIDE + 88, w - SIDE - 96
            if len(line) > 1 and right - left > 40:
                step = (right - left) / (len(line) - 1)
                draw_line(p, [QPointF(left + i * step, y + 37 - 26 * v / 99) for i, v in enumerate(line)], 1.7, col(HOT, 255), grown)
            two = chg is not None                                 # Bitcoin's share of the market has no change of its own
            self.write(p, str(it.get("price", "-")), w - SIDE - 100, y + 6 * two, 100, 20 if two else self.HIGH, 15, INK, right=True)
            if two:
                self.write(p, "%+.1f%%" % (chg + 0.0), w - SIDE - 100, y + 25, 100, 17, 13, GOOD if chg >= 0 else BAD, right=True)
