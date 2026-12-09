"""The standalone face app: a window showing one head, controlled by other programs over HTTP.

    /python/.venv/bin/python -m facekit.app [model.glb] [--port 8765] [--host 127.0.0.1] [--token T]
                                            [--no-idle] [--wander] [--size 720x900] [--cpu]

/python/custom_libs is on PYTHONPATH, so it runs from any folder. The model defaults to
$FACEKIT_MODEL, else /python/glb_models/smooth_head_onyx_black.glb. It prints the control address; see README.md for the commands, or use
facekit.client.FaceClient. In the window: drag turns the view, the wheel zooms, W toggles wireframe,
R replays the last utterance, Space blinks, Esc stops speaking.
"""
import argparse
import os
import random
import sys
import time

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import QApplication

from facekit.control import CommandError, Controller
from facekit.face import Face
from facekit.renderer import log, use_cpu
from facekit.server import ControlServer
from facekit.view import FaceView

DEFAULT = os.environ.get("FACEKIT_MODEL", "/python/glb_models/smooth_head_onyx_black.glb")
CAPTION_HOLD_S = 1.5            # captions stay this long after the voice ends
CAPTION_WORDS = 12              # at most this many words on screen


class FaceApp(FaceView):
    def __init__(self, face):
        super().__init__(face)
        self.controller = Controller(face, self)
        self.wander = False
        self._next_look = time.monotonic() + 2.0
        self._caption = None            # (words, index) of the utterance on screen
        self._caption_until = None
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        # commands are also served when no frames are drawn (still loading, or the render failed)
        self.ctl_timer = QTimer(self, interval=50, timeout=self.controller.drain)
        self.ctl_timer.start()

    def before_frame(self, now, dt):
        self.controller.drain()
        if self.wander and now > self._next_look and not self.face._anims.get("gaze_yaw"):
            self.face.look_at((random.uniform(-0.3, 0.3), random.uniform(-0.15, 0.15)), seconds=0.25)
            self._next_look = now + random.uniform(1.5, 4.0)
        cap = self.face.caption
        if cap is not None:
            if cap != self._caption:
                self._caption = (cap[0], cap[1])
                self.update()
            self._caption_until = None
        elif self._caption is not None:
            if self._caption_until is None:
                self._caption_until = now + CAPTION_HOLD_S
            elif now >= self._caption_until:
                self._caption, self._caption_until = None, None
                self.update()

    def paint_extra(self, p):
        if self._caption is None:
            return
        words, idx = self._caption
        if idx < 0:
            return
        shown = words[max(0, idx + 1 - CAPTION_WORDS):idx + 1]
        text = " ".join(shown)
        font = QFont(self.font())
        font.setPointSizeF(max(12.0, self.height() / 45))
        p.setFont(font)
        fm = QFontMetrics(font)
        w = min(self.width() - 40, fm.horizontalAdvance(text) + 32)
        h = fm.height() + 18
        r = QRectF((self.width() - w) / 2, self.height() - h - 24, w, h)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 160))
        p.drawRoundedRect(r, 10, 10)
        p.setPen(QColor(255, 255, 255, 235))
        p.drawText(r.adjusted(16, 0, -16, 0), Qt.AlignmentFlag.AlignCenter,
                   fm.elidedText(text, Qt.TextElideMode.ElideLeft, int(r.width() - 32)))

    def keyPressEvent(self, e):
        k = e.key()
        if k == Qt.Key.Key_W and self.face.wire_supported:
            self.wire = not self.wire
        elif k == Qt.Key.Key_R:
            try:
                self.controller.run("replay")
            except CommandError as exc:
                log(str(exc))
        elif k == Qt.Key.Key_Space:
            self.face.blink()
        elif k == Qt.Key.Key_Escape:
            self.face.stop_speaking()
        else:
            super().keyPressEvent(e)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m facekit.app", description=__doc__.split("\n")[0])
    ap.add_argument("model", nargs="?", default=DEFAULT)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--token", default=os.environ.get("FACEKIT_TOKEN"))
    ap.add_argument("--no-idle", action="store_true", help="no head sway and no automatic blinks")
    ap.add_argument("--wander", action="store_true", help="eyes look around now and then")
    ap.add_argument("--size", default="720x900")
    ap.add_argument("--low-mem", action="store_true", help="half-size maps (small GPUs)")
    ap.add_argument("--cpu", action="store_true",
                    help="render on the CPU (Mesa lavapipe), no anti-aliasing; fine for light rigged heads")
    a = ap.parse_args(argv)
    if a.cpu:
        try:
            log(f"rendering on the CPU: {use_cpu()}, anti-aliasing off")
        except RuntimeError as exc:
            print(f"facekit app: {exc}", file=sys.stderr)
            return 2
    app = QApplication(sys.argv[:1])
    face = Face(a.model, low_mem=a.low_mem, auto_blink=not a.no_idle, idle=not a.no_idle)
    win = FaceApp(face)
    win.wander = a.wander
    try:
        server = ControlServer(win.controller, a.host, a.port, a.token).start()
    except (OSError, ValueError) as exc:
        print(f"facekit app: cannot listen on {a.host}:{a.port}: {exc}", file=sys.stderr)
        return 2
    host, port = server.address
    log(f"control: http://{host}:{port}/v1/  (events: /v1/events, frame: /v1/frame.png)")
    win.setWindowTitle(f"facekit - {os.path.basename(a.model)} - :{port}")
    w, h = (int(x) for x in a.size.lower().split("x"))
    win.resize(w, h)
    win.show()
    code = app.exec()
    server.stop()
    return code


if __name__ == "__main__":
    sys.exit(main())
