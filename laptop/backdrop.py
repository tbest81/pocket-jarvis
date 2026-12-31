"""The ground of the full-screen HUD: near-black with a red glow, and four soft waves that run over it. Only the few points under the
waves are touched for each frame, so that 60 frames a second cost next to nothing. (Drawn as lines they took so long that they moved 8
times a second.)"""
import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QRadialGradient

GROUND = QColor(6, 3, 4)
WAVE = ((16, 226), (8, 32), (0, 32))                             # red, green, blue, and where each stands in a point
THICK = 3.6


class Backdrop:
    def __init__(self, width, height, ratio, phases):
        self.ratio, self.phases = ratio, phases
        self.w, self.h = max(1, round(width * ratio)), max(1, round(height * ratio))
        self.image = QImage(self.w, self.h, QImage.Format_RGB32)
        self.image.fill(GROUND)
        glow = QRadialGradient(QPointF(self.w / 2, self.h * .4), self.w * .5)
        for at, c in ((0, QColor(160, 10, 10, 70)), (.6, QColor(120, 8, 8, 28)), (1, QColor(0, 0, 0, 0))):
            glow.setColorAt(at, c)
        p = QPainter(self.image)
        p.fillRect(self.image.rect(), QBrush(glow))
        p.end()
        self.now = np.frombuffer(self.image.bits(), np.uint32)            # one number for each point: 0xffRRGGBB
        self.across = self.image.bytesPerLine() // 4
        self.still, self.was = self.now.copy(), []
        self.x = np.arange(self.w, dtype=np.float32) / ratio
        self.half = THICK * ratio / 2
        self.rows = np.arange(int(2 * self.half) + 3)[:, None]

    def move(self, t):
        """The waves as they are at the time t (seconds)."""
        for at in self.was:
            self.now[at] = self.still[at]
        self.was, width, height = [], self.w / self.ratio, self.h / self.ratio
        for i, phase in enumerate(self.phases):
            speed, size = .13 + .04 * i, 26 + 10 * (i % 3)
            y = height * (.14 + .72 * i / max(1, len(self.phases) - 1)) + np.sin(self.x * .004 + t * speed * 2 + phase) * size \
                + np.sin(self.x * .009 - t * speed * 2.8 + phase * 1.7) * size * .3
            y = (y * self.ratio).astype(np.float32)
            strong = .216 * (.25 + .9 * (.5 + .5 * np.sin(self.x / width * 2.8 * math.pi - t * speed * 2.6 - phase)))
            rows = np.floor(y - self.half) + self.rows
            cover = (np.clip(self.half + .5 - np.abs(rows + .5 - y), 0, 1) * strong).astype(np.float32)
            at = np.clip(rows, 0, self.h - 1).astype(np.intp) * self.across + np.arange(self.w)
            under = self.still[at]
            new = np.full(at.shape, 0xff000000, np.uint32)
            for shift, colour in WAVE:
                c = ((under >> shift) & 255).astype(np.float32)
                new |= (c + (colour - c) * cover + .5).astype(np.uint32) << np.uint32(shift)
            self.now[at] = new
            self.was.append(at)

    def paint(self, p, region):
        """Lays the parts of it that this region needs on the window. Without soft edges: at a scale of 125% two parts meet in the middle
        of a row of dots, each covered it by half, and there what is behind the window shone through (31 Dec: a white line)."""
        r = self.ratio
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.setRenderHint(QPainter.Antialiasing, False)
        p.setRenderHint(QPainter.SmoothPixmapTransform, False)
        for q in region:
            p.drawImage(QRectF(q), self.image, QRectF(q.x() * r, q.y() * r, q.width() * r, q.height() * r), Qt.ColorOnly)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
