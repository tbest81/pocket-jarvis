"""What the 9000 points of light in the middle of the HUD can form: a ball, candles, an open book, a moon, a street map ... Each figure is
an array of N places (x, y, z) in a box of about -1.3 .. 1.3; holo.py moves the points from one to the next."""
import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPolygonF

N = 9000
TAU = 2 * math.pi
_rng = np.random.default_rng(7)


SEEDS = _rng.random((N, 4)).astype(np.float32)                   # what differs from point to point; the graphics card has them too
KNOT, THREAD, NERVES = .2, .93, 96                              # "mind": points with SEEDS[:, 0] below KNOT are knots, up to THREAD threads


def _r(n=N):
    return _rng.random(n)


def _bell(n=N):
    return (_r(n) + _r(n) + _r(n) - 1.5) / 1.5


def _xyz(x, y, z):
    return np.stack([x, y, z], 1).astype(np.float32)


def _mix(*parts):
    """Several (share, function of n) one after another, together N points."""
    left, out = N, []
    for share, make in parts[:-1]:
        n = int(N * share)
        out.append(make(n))
        left -= n
    return np.concatenate(out + [parts[-1][1](left)]).astype(np.float32)


# ---------------------------------------------------------------- what they can be, in a box of about -1.3 .. 1.3
def ball():
    u, a, r = 2 * _r() - 1, TAU * _r(), _r()
    s, q = np.sqrt(1 - u * u), np.where(_r() < .3, .86 + .12 * r, r ** .45 * .94)
    return _xyz(q * s * np.cos(a), q * u, q * s * np.sin(a))


def _shell(n, r):
    """n places spread evenly over a sphere, each a little out of line."""
    i = np.arange(n) + .5
    u, a = 1 - 2 * i / n, i * 2.39996
    s = np.sqrt(1 - u * u)
    return np.stack([s * np.cos(a), u, s * np.sin(a)], 1) * (r - .06 + .12 * _rng.random((n, 1))) + .07 * (_rng.random((n, 3)) - .5)


def mind():
    """A small net of nerves in the shape of the ball. Light runs along its threads while he thinks (holo.py)."""
    knots = np.concatenate([_shell(34, .9), _shell(11, .46), np.zeros((1, 3))])
    far = np.linalg.norm(knots[:, None] - knots[None], axis=2) + 9 * np.eye(len(knots))
    near = {tuple(sorted((i, int(j)))) for i in range(len(knots)) for j in np.argsort(far[i])[:4]}
    near = np.array(sorted(near, key=lambda ij: far[ij])[:NERVES])
    a, b = knots[near[:, 0]], knots[near[:, 1]]
    bend = (a + b) / 2 * 1.06 + .16 * (_rng.random(a.shape) - .5)
    x, u, which = SEEDS[:, 0], SEEDS[:, 1:2], SEEDS[:, 2]
    i, k = (which * len(near)).astype(int), (which * len(knots)).astype(int)
    thread = (1 - u) ** 2 * a[i] + 2 * u * (1 - u) * bend[i] + u ** 2 * b[i] + .005 * _bell((N, 3))
    knot = knots[k] + (.022 + .02 * (k % 5 == 0))[:, None] * _bell((N, 3)) * 1.6
    out = np.where((x < KNOT)[:, None], knot, np.where((x < THREAD)[:, None], thread, ball()))
    return (out * .8).astype(np.float32)


CLOSES = np.array([-.62, -.46, -.55, -.34, -.16, -.27, -.04, .13, .02, .27, .44, .36, .66])


def candles(way=""):
    """Candles with a line over them; "down" when it goes badly."""
    c = CLOSES[::-1] if way == "down" else CLOSES
    at = lambda n: _rng.integers(0, 12, n)                                                     # noqa: E731

    def body(n):
        i = at(n)
        lo, hi = np.minimum(c[i], c[i + 1]), np.maximum(c[i], c[i + 1])
        return _xyz(-1.21 + i * .22 + (_r(n) - .5) * .13, lo - .012 + (hi - lo + .024) * _r(n), (_r(n) - .5) * .13)

    def wick(n):
        i = at(n)
        lo, hi = np.minimum(c[i], c[i + 1]), np.maximum(c[i], c[i + 1])
        return _xyz(-1.21 + i * .22 + .007 * _bell(n), lo - .12 + (hi - lo + .26) * _r(n), .007 * _bell(n))

    def line(n):
        u = _r(n) * 12
        i = np.minimum(u.astype(int), 11)
        return _xyz(-1.32 + u * .22, c[i] + (c[i + 1] - c[i]) * (u - i) + .34 + .012 * _bell(n), -.2 + .012 * _bell(n))
    return _mix((.16, wick), (.14, line), (1, body))


def _sampled(paint, w, h, n):
    """n places on what paint(painter) draws in white on a picture of w x h."""
    img = QImage(w, h, QImage.Format_RGB32)
    img.fill(QColor(0, 0, 0))
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(255, 255, 255))
    paint(p)
    p.end()
    a = np.frombuffer(img.constBits(), np.uint8).reshape(h, img.bytesPerLine())[:, 1:w * 4:4]
    ys, xs = np.nonzero(a > 120)
    if not len(xs):
        ys, xs = np.array([h // 2]), np.array([w // 2])
    i = _rng.integers(0, len(xs), n)
    return xs[i] + _r(n), ys[i] + _r(n)


def _letters(text, width):
    """n -> places on this text, width wide and in the middle."""
    def paint(p):
        f = QFont("Segoe UI", 10, QFont.Bold)
        f.setPixelSize(int(min(210, 900 / max(1, len(text)))))
        p.setFont(f)
        p.setPen(QPen(QColor(255, 255, 255)))
        p.drawText(QRectF(0, 0, 520, 240), Qt.AlignCenter, text)

    def places(n):
        x, y = _sampled(paint, 520, 240, n)
        return _xyz((x - 260) / 260 * width, (120 - y) / 260 * width, .07 * (2 * _r(n) - 1))
    return places


def book(number=""):
    """An open book, with a number over it (the days left)."""
    def pages(n):
        side, u, v = np.where(_r(n) < .5, -1, 1), _r(n), _r(n)
        v = np.where(_r(n) < .6, np.round(v * 8) / 8, v)                                       # most of it are the lines of the text
        lift = -.72 if number else -.25
        return _xyz(side * u * 1.05, lift + .17 * np.sin(math.pi * u ** .7) + .006 * _bell(n), (v - .5) * .95)
    if not number:
        return _mix((1, pages))
    over = _letters(number, 1.05)
    return _mix((.56, lambda n: over(n) + np.array([0, .36, 0], np.float32)), (1, pages))


def words(text):
    return _mix((1, _letters(text, 1.25)))


def moon(_=""):
    stars = np.array([[.62, .62], [.95, .18], [.5, -.05], [.82, -.5], [1.12, .72], [.3, .32], [1.2, -.2]])

    def star(n):
        i, flat, u = _rng.integers(0, 7, n), _r(n) < .5, _bell(n) * .075
        return _xyz(stars[i, 0] + np.where(flat, u, .014 * _bell(n)), stars[i, 1] + np.where(flat, .014 * _bell(n), u), .3 * np.sin(i * 2.))

    def crescent(n):
        x, y = 2 * _r(n * 12) - 1, 2 * _r(n * 12) - 1
        ok = np.nonzero((x * x + y * y < 1) & (np.hypot(x - .5, y - .16) > .84))[0][:n]
        x, y = x[ok], y[ok]
        return _xyz(x * 1.02 + .12, y * 1.02, np.where(_r(len(x)) < .5, -.42, .42) * np.sqrt(1 - x * x - y * y))
    return _mix((.13, star), (1, crescent))


def sun(_=""):
    def disc(n):
        u, a, r = 2 * _r(n) - 1, TAU * _r(n), .52 * _r(n) ** .4
        s = np.sqrt(1 - u * u)
        return _xyz(r * s * np.cos(a), r * u, r * s * np.sin(a))

    def rays(n):
        i, u = _rng.integers(0, 14, n), _r(n)
        a, r, off = i / 14 * TAU, .68 + (.2 + .14 * (i % 2)) * u, .02 * (1.3 - u) * _bell(n) * 1.6
        return _xyz(r * np.cos(a) - off * np.sin(a), r * np.sin(a) + off * np.cos(a), .03 * _bell(n))
    return _mix((.4, rays), (1, disc))


def city(_=""):
    def pin(n):
        y, a = _r(n), TAU * _r(n)
        r = np.where(y < .5, .02 + .38 * y, .21 * np.sqrt(np.maximum(0, 1 - ((y - .62) / .38) ** 2)))
        return _xyz(.18 + r * np.cos(a), -.2 + y * .98, .1 + r * np.sin(a))

    def river(n):
        u = _r(n)
        return _xyz(-1.12 + 2.24 * u, np.full(n, -.21), .56 + .22 * np.sin(u * 5 + 1) + .045 * _bell(n))

    def streets(n):
        i, across, u = _rng.integers(-6, 7, n * 3), _r(n * 3) < .5, 2.6 * _r(n * 3) - 1.3
        o = i * .21 + i % 3 * .03
        x, z = np.where(across, u, o), np.where(across, o, u)
        ok = np.nonzero(x * x + z * z < 1.6)[0][:n]
        x, z = x[ok], z[ok]
        m = len(x)
        return _xyz(.9 * (.978 * x - .208 * z) + .006 * _bell(m), np.full(m, -.2), .9 * (.208 * x + .978 * z) + .006 * _bell(m))
    return _mix((.2, pin), (.1, river), (1, streets))


def cup(_=""):
    def wall(n):
        y, a = _r(n), TAU * _r(n)
        r = .37 + .19 * y ** .6
        return _xyz(r * np.cos(a), -.55 + .68 * y, r * np.sin(a))

    def coffee(n):
        r, a = .5 * np.sqrt(_r(n)), TAU * _r(n)
        return _xyz(r * np.cos(a), np.full(n, .05), r * np.sin(a))

    def handle(n):
        h, a = math.pi * (_r(n) - .5), TAU * _r(n)
        return _xyz(.5 + .27 * np.cos(h) + .03 * np.cos(a), -.2 + .2 * np.sin(h) + .03 * np.sin(a), .03 * _bell(n))

    def saucer(n):
        r, a = .95 * np.sqrt(.12 + .88 * _r(n)), TAU * _r(n)
        return _xyz(r * np.cos(a), -.6 + .05 * r * r, r * np.sin(a))

    def steam(n):
        s, y = _rng.integers(-1, 2, n), _r(n)
        return _xyz(s * .2 + .08 * np.sin(y * 6.5 + s * 2) + .03 * _bell(n) * (1 + y), .22 + y * .72, .05 * _bell(n))
    return _mix((.5, wall), (.13, coffee), (.1, handle), (.1, saucer), (1, steam))


def globe(_=""):
    def grid(n):
        a, u, turn = TAU * _r(n), _r(n), _r(n) < .5
        lat = np.where(turn, np.round((u - .5) * 8) / 8 * math.pi, (u - .5) * math.pi)
        lon = np.where(turn, a, np.round(a / TAU * 12) / 12 * TAU)
        return _xyz(np.cos(lat) * np.cos(lon), np.sin(lat), np.cos(lat) * np.sin(lon)) * .98

    def land(n):
        a, u = TAU * _r(n * 4), 2 * _r(n * 4) - 1
        ok = np.nonzero(np.sin(a * 2 + 1) * np.cos(u * 4) + .6 * np.sin(a * 3 - u * 5) > .45)[0][:n]
        a, u = a[ok], u[ok]
        s = np.sqrt(1 - u * u)
        return _xyz(s * np.cos(a), u, s * np.sin(a))
    return _mix((.45, land), (1, grid))


def _icon(paint, deep=.09):
    def make(kind=""):
        x, y = _sampled((lambda p: paint(p, kind)) if paint is _cloud else paint, 400, 400, N)
        return _xyz((x - 200) / 165, (200 - y) / 165, deep * (2 * _r() - 1))
    return make


def _cloud(p, kind):
    if kind == "dry":                                             # without rain it hangs in the middle
        p.translate(0, 38)
    for x, y, r in ((135, 185, 58), (205, 150, 78), (275, 185, 56)):
        p.drawEllipse(QPointF(x, y), r, r)
    p.drawRoundedRect(QRectF(80, 178, 250, 66), 33, 33)
    for x, y in () if kind == "dry" else ((130, 275), (180, 300), (230, 275), (280, 300), (155, 330), (255, 335)):
        p.drawRoundedRect(QRectF(x, y, 9, 34), 4, 4)


def _letter(p):
    p.setPen(QPen(QColor(255, 255, 255), 15, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(55, 105, 290, 200), 18, 18)
    p.drawPolyline(QPolygonF([QPointF(62, 118), QPointF(200, 222), QPointF(338, 118)]))


def _bell_icon(p):
    path = QPainterPath(QPointF(80, 285))
    path.cubicTo(120, 250, 100, 110, 200, 95)
    path.cubicTo(300, 110, 280, 250, 320, 285)
    path.closeSubpath()
    p.drawPath(path)
    p.drawEllipse(QPointF(200, 318), 27, 22)
    p.drawEllipse(QPointF(200, 88), 17, 17)


def _note(p):
    p.drawEllipse(QPointF(130, 300), 44, 33)
    p.drawEllipse(QPointF(285, 268), 44, 33)
    p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in ((156, 300), (156, 105), (329, 70), (329, 268), (311, 268), (311, 128), (174, 156),
                                                        (174, 300))]))


FIGURES = {"ball": ball, "mind": mind, "candles": candles, "book": book, "words": words, "moon": moon, "sun": sun, "city": city, "cup": cup,
           "globe": globe, "cloud": _icon(_cloud), "mail": _icon(_letter, .05), "bell": _icon(_bell_icon, .12), "note": _icon(_note)}
