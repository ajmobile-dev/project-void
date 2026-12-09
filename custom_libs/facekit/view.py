"""FaceView: a standalone Qt widget that shows a Face. Drag turns the view, the wheel zooms."""
import math
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget

from .face import Face


class FaceView(QWidget):
    def __init__(self, face, parent=None, background=QColor(24, 24, 28)):
        super().__init__(parent)
        self.face = face if isinstance(face, Face) else Face(face)
        self.background = background
        self.wire = False
        self.img = None
        self._drag = None
        self._t = time.monotonic()
        self.on_view_change = None        # callback after a drag or wheel turned/zoomed the view
        self.setMinimumSize(300, 300)
        self.timer = QTimer(self, interval=16, timeout=self.tick)
        self.timer.start()

    # hooks for subclasses
    def before_frame(self, now, dt):
        pass

    def paint_extra(self, painter):
        pass

    def tick(self):
        now = time.monotonic()
        self.before_frame(now, now - self._t)
        self._t = now
        dpr = self.devicePixelRatioF()
        img = self.face.render(int(self.width() * dpr), int(self.height() * dpr),
                               mode="wire" if self.wire else "textured")
        if img is not None:
            img.setDevicePixelRatio(dpr)
            self.img = img
            self.frame_ready()
            self.update()
        elif self.face.failed:
            self.timer.stop()
            self.update()

    def frame_ready(self):
        pass

    def paintEvent(self, _e):
        p = QPainter(self)
        p.fillRect(self.rect(), self.background)
        if self.img is None:
            p.setPen(QColor(200, 200, 200))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                       "Render failed - see terminal" if self.face.failed else "Loading model and building the face...")
        else:
            p.drawImage(0, 0, self.img)
            self.paint_extra(p)
        p.end()

    def mousePressEvent(self, e):
        self._drag = e.position()

    def mouseMoveEvent(self, e):
        if self._drag is not None:
            d = e.position() - self._drag
            self._drag = e.position()
            f = self.face
            f.view_yaw = (f.view_yaw + d.x() * 0.01) % (2 * math.pi)
            f.view_pitch = max(-1.2, min(1.2, f.view_pitch + d.y() * 0.01))
            if self.on_view_change:
                self.on_view_change()

    def mouseReleaseEvent(self, _e):
        self._drag = None

    def wheelEvent(self, e):
        self.face.zoom = max(1.0, min(8.0, self.face.zoom * 1.15 ** (e.angleDelta().y() / 120)))
        if self.on_view_change:
            self.on_view_change()

    def closeEvent(self, e):
        self.timer.stop()
        self.face.close()
        super().closeEvent(e)
