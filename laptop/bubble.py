"""The short notice bubble shown at the top of the screen."""
from PySide6.QtCore import Qt, QTimer, QPropertyAnimation, QEasingCurve, QPoint
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QLabel


class Bubble(QLabel):
    """Short notice at the top centre of the screen, in the HUD's red theme.
    Slides/fades in, stays a few seconds, fades out."""

    def __init__(self, orb):
        super().__init__()
        self.orb = orb
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowTransparentForInput)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWordWrap(True)
        self.setMaximumWidth(620)
        self.setStyleSheet(
            "QLabel { background: transparent; color: #f3e4e4; padding: 11px 20px 11px 24px; "
            "font-family: 'Segoe UI'; font-size: 14px; }")
        self.fade = QPropertyAnimation(self, b"windowOpacity", self)
        self.slide = QPropertyAnimation(self, b"pos", self)
        self.hide_timer = QTimer(self)
        self.hide_timer.setSingleShot(True)
        self.hide_timer.timeout.connect(self._fade_out)

    def paintEvent(self, e):
        from PySide6.QtGui import QPainter, QColor, QPen, QBrush, QPainterPath
        from PySide6.QtCore import QRectF
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(r, 12, 12)
        p.setPen(QPen(QColor(225, 40, 40, 160), 1.2))
        p.setBrush(QBrush(QColor(16, 6, 8, 238)))
        p.drawPath(path)
        bar = QPainterPath()
        bar.addRoundedRect(QRectF(r.left() + 7, r.top() + 9, 3.5, r.height() - 18), 1.7, 1.7)
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(QColor(255, 42, 42)))
        p.drawPath(bar)
        p.end()
        super().paintEvent(e)

    def show_text(self, text, secs):
        self.hide_timer.stop()
        self.fade.stop()
        self.slide.stop()
        if getattr(self, "_hide_hooked", False):
            self.fade.finished.disconnect(self.hide)
            self._hide_hooked = False
        self.setText(text)
        # one line when it fits, otherwise a wide (not tall and narrow) box
        self.setFixedWidth(max(180, min(600, self.fontMetrics().horizontalAdvance(text) + 64)))
        self.setFixedHeight(self.heightForWidth(self.width()) + 6)
        screen = QGuiApplication.screenAt(self.orb.geometry().center()) or QGuiApplication.primaryScreen()
        sg = screen.availableGeometry()
        x = sg.left() + (sg.width() - self.width()) // 2
        y = sg.top() + 26
        self.setWindowOpacity(0.0)
        self.move(x, y - 14)
        self.show()
        self.raise_()
        self.slide.setDuration(220)
        self.slide.setStartValue(QPoint(x, y - 14))
        self.slide.setEndValue(QPoint(x, y))
        self.slide.setEasingCurve(QEasingCurve.OutCubic)
        self.fade.setDuration(220)
        self.fade.setStartValue(0.0)
        self.fade.setEndValue(1.0)
        self.slide.start()
        self.fade.start()
        self.hide_timer.start(int(secs * 1000))

    def _fade_out(self):
        self.fade.stop()
        self.fade.setDuration(350)
        self.fade.setStartValue(self.windowOpacity())
        self.fade.setEndValue(0.0)
        if not getattr(self, "_hide_hooked", False):
            self.fade.finished.connect(self.hide)
            self._hide_hooked = True
        self.fade.start()
