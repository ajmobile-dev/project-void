import sys
import threading
import time
import cv2
from PyQt6.QtCore import Qt, QRectF, QSize, pyqtSignal as Signal
from PyQt6.QtGui import (
    QImage,
    QPixmap,
    QPainter,
    QPainterPath,
    QColor,
    QFont,
    QPen,
    QIcon,
)
from PyQt6.QtWidgets import (
    QFrame,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QComboBox,
)

# Optional hardware & utility imports from /python/bin or custom_libs
try:
    from webcam_discovery import get_webcams
except ImportError:
    def get_webcams() -> list[tuple[str, int]]:
        found = []
        for idx in range(6):
            cap = cv2.VideoCapture(idx)
            if cap is not None and cap.isOpened():
                found.append((f"VIDEO DEVICE {idx}", idx))
                cap.release()
        return found

try:
    from _webcam_utils import stream as _external_webcam_stream
except ImportError:
    _external_webcam_stream = None

try:
    import _audio
except ImportError:
    class _FallbackAudio:
        _muted = False
        @classmethod
        def is_mic_muted(cls) -> bool:
            return cls._muted
        @classmethod
        def mute(cls, status: bool):
            cls._muted = bool(status)
    _audio = _FallbackAudio()


def _fallback_stream_generator(device_index: int):
    cap = cv2.VideoCapture(device_index)
    try:
        while cap.isOpened():
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            ok_enc, buf = cv2.imencode(".jpg", frame)
            if ok_enc:
                yield buf.tobytes()
            time.sleep(0.04)
    finally:
        cap.release()


class WebcamCanvas(QFrame):
    """Inner 2D QPainter canvas matching v4_delores_ui.py's exact diagonal hatch & frame scaling."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pixmap = None
        self.is_paused = False
        self.is_off = True

    def set_frame(self, frame_bytes: bytes):
        if frame_bytes and not self.is_paused and not self.is_off:
            image = QImage.fromData(frame_bytes)
            if not image.isNull():
                self.pixmap = QPixmap.fromImage(image)
                self.update()

    def set_paused(self, paused: bool):
        self.is_paused = paused
        self.update()

    def set_off(self, off: bool):
        self.is_off = off
        if off:
            self.pixmap = None
        self.update()


class WebcamWidget(QFrame):
    """
    Complete Bottom-Left Webcam Panel from v4_delores_ui.py:
    - Diagonal hatch standby canvas
    - LIVE WEBCAM FEED // VIEWPORT: OFF header + PAUSE/RESUME button
    - SELECT CAM: OFF QComboBox populated via get_webcams()
    - Custom-painted circular two-tone microphone mute button synced to _audio.is_mic_muted()
    - Background _camera_stream_worker with FaceIDService.label_img_bytes() and 5.0s MJPEG batching
    """
    sig_camera_frame = Signal(bytes)
    mjpegBatchReady = Signal(bytes)
    streamStatusChanged = Signal(str)

    def __init__(
        self,
        face_id_service=None,
        enable_mic_monitor: bool = True,
        parent=None,
    ):
        super().__init__(parent)
        self.setProperty("class", "panel")

        self.pixmap: QPixmap | None = None
        self.is_paused: bool = False
        self.is_off: bool = True
        self._latest_frame_bytes: bytes = b""

        self.id_service = face_id_service
        self.camera_list: list[tuple[str, int]] = []
        try:
            self.camera_list = list(get_webcams())
        except Exception as e:
            print(f"[WebcamWidget] get_webcams() warning: {e}", file=sys.stderr)

        self.active_stream: threading.Thread | None = None
        self.stream_active_index: int = -1
        self.stream_paused: bool = False
        self.window_is_open: bool = True

        self.motion_jpeg_buffer: list[bytes] = []
        self._mjpeg_batch_start: float | None = None

        # Layout matching v4_delores_ui.py lines 522-569
        w_layout = QVBoxLayout(self)
        w_layout.setContentsMargins(10, 8, 10, 10)

        w_header = QHBoxLayout()
        self.w_status_lbl = QLabel("LIVE WEBCAM FEED // VIEWPORT: OFF")
        self.w_status_lbl.setProperty("class", "panel-title")
        w_header.addWidget(self.w_status_lbl)
        w_header.addStretch()

        self.pause_btn = QPushButton("PAUSE")
        self.pause_btn.setVisible(False)
        self.pause_btn.clicked.connect(self._toggle_pause)
        w_header.addWidget(self.pause_btn)
        w_layout.addLayout(w_header)
        w_layout.addStretch()

        w_ctrls = QHBoxLayout()
        w_ctrls.setSpacing(8)
        self.cam_combo = QComboBox()
        self.cam_combo.addItem("SELECT CAM: OFF", -1)
        for name, idx in self.camera_list:
            self.cam_combo.addItem(f"{str(name)[:14]} ({idx})", idx)
        self.cam_combo.currentIndexChanged.connect(
            self._on_cam_selection_changed
        )
        w_ctrls.addWidget(self.cam_combo)

        # Circular Mute Button placed immediately to the right of the camera dropdown
        self.mute_btn = QPushButton()
        self.mute_btn.setCheckable(True)
        self.mute_btn.setChecked(False)
        self.mute_btn.setFixedSize(28, 28)
        self.mute_btn.setIconSize(QSize(26, 26))
        self.mute_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mute_btn.setToolTip("Mute: OFF (Click to mute)")
        self.mute_btn.setStyleSheet(
            "QPushButton { background: transparent; border: none; padding: 0px; }"
            "QPushButton:hover { background: transparent; border: none; }"
        )
        self.mute_btn.setIcon(self._create_mic_icon(is_on=False))
        self.mute_btn.toggled.connect(self._toggle_mute)
        w_ctrls.addWidget(self.mute_btn)

        w_ctrls.addStretch()
        w_layout.addLayout(w_ctrls)

        self.sig_camera_frame.connect(self.set_frame)

        if enable_mic_monitor:
            self.monitor_microphone = threading.Thread(
                target=self._update_microphone_state, daemon=True
            )
            self.monitor_microphone.start()

    @staticmethod
    def _create_mic_icon(is_on: bool, size: int = 26) -> QIcon:
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        outer_color = QColor("#3d3d3d") if is_on else QColor("#c93b3b")
        inner_color = QColor("#555555") if is_on else QColor("#e05252")

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(outer_color)
        painter.drawEllipse(QRectF(1, 1, size - 2, size - 2))

        painter.setBrush(inner_color)
        painter.drawEllipse(QRectF(2.5, 2.5, size - 5, size - 5))

        painter.setBrush(QColor("#ffffff"))
        cap_w = size * 0.24
        cap_h = size * 0.36
        cap_x = (size - cap_w) / 2.0
        cap_y = size * 0.20
        painter.drawRoundedRect(
            QRectF(cap_x, cap_y, cap_w, cap_h), cap_w / 2.0, cap_w / 2.0
        )

        pen = QPen(QColor("#ffffff"))
        pen.setWidthF(size * 0.065)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)

        arc_w = size * 0.40
        arc_h = size * 0.34
        arc_x = (size - arc_w) / 2.0
        arc_y = size * 0.33

        path = QPainterPath()
        path.moveTo(arc_x, arc_y + arc_h * 0.25)
        path.lineTo(arc_x, arc_y + arc_h * 0.5)
        path.arcTo(QRectF(arc_x, arc_y, arc_w, arc_h), 180, 180)
        path.lineTo(arc_x + arc_w, arc_y + arc_h * 0.25)
        painter.drawPath(path)

        center_x = size / 2.0
        stem_top = arc_y + arc_h
        stem_bot = size * 0.77
        painter.drawLine(
            int(round(center_x)),
            int(round(stem_top)),
            int(round(center_x)),
            int(round(stem_bot)),
        )

        base_w = size * 0.24
        painter.drawLine(
            int(round(center_x - base_w / 2.0)),
            int(round(stem_bot)),
            int(round(center_x + base_w / 2.0)),
            int(round(stem_bot)),
        )

        painter.end()
        return QIcon(pixmap)

    def _toggle_mute(self):
        try:
            status = not _audio.is_mic_muted()
            _audio.mute(status)
            self.mute_btn.setIcon(self._create_mic_icon(is_on=status))
            self.mute_btn.setToolTip("off" if status else "on")
        except Exception as e:
            print(f"[WebcamWidget] Mute toggle error: {e}", file=sys.stderr)

    def _update_microphone_state(self):
        while self.window_is_open:
            try:
                muted = _audio.is_mic_muted()
                self.mute_btn.setIcon(self._create_mic_icon(is_on=muted))
                self.mute_btn.setToolTip("off" if muted else "on")
            except Exception:
                pass
            time.sleep(1.5)

    def set_frame(self, frame_bytes: bytes):
        if frame_bytes and not self.is_paused and not self.is_off:
            self._latest_frame_bytes = frame_bytes
            image = QImage.fromData(frame_bytes)
            if not image.isNull():
                self.pixmap = QPixmap.fromImage(image)
                self.update()

    def get_latest_frame_bytes(self) -> bytes:
        return self._latest_frame_bytes

    def set_paused(self, paused: bool):
        self.is_paused = paused
        self.update()

    def set_off(self, off: bool):
        self.is_off = off
        if off:
            self.pixmap = None
        self.update()

    def _toggle_pause(self):
        self.stream_paused = not self.stream_paused
        self.set_paused(self.stream_paused)
        self.pause_btn.setText("RESUME" if self.stream_paused else "PAUSE")

    def _on_cam_selection_changed(self, index: int):
        dev_idx = self.cam_combo.currentData()
        self.stream_active_index = dev_idx
        self.stream_paused = False

        if dev_idx == -1 or dev_idx is None:
            self.set_off(True)
            self.pause_btn.setVisible(False)
            self.w_status_lbl.setText("LIVE WEBCAM FEED // VIEWPORT: OFF")
            self.active_stream = None
            self.streamStatusChanged.emit("OFF")
        else:
            self.set_off(False)
            self.pause_btn.setVisible(True)
            self.pause_btn.setText("PAUSE")
            self.w_status_lbl.setText(
                f"LIVE WEBCAM FEED // DEV {dev_idx}: ACTIVE"
            )
            self.streamStatusChanged.emit(f"DEV {dev_idx}: ACTIVE")
            t = threading.Thread(
                target=self._camera_stream_worker, args=(dev_idx,), daemon=True
            )
            self.active_stream = t
            t.start()

    def build_mjpeg(self, frame: bytes, duration: float = 5.0) -> bytes | None:
        now = time.time()
        if self._mjpeg_batch_start is None:
            self._mjpeg_batch_start = now

        self.motion_jpeg_buffer.append(frame)
        elapsed = now - self._mjpeg_batch_start
        if elapsed < duration:
            return None

        mjpeg_data = b"".join(self.motion_jpeg_buffer)
        self.motion_jpeg_buffer.clear()
        self._mjpeg_batch_start = now
        return mjpeg_data

    def _camera_stream_worker(self, device_index: int):
        try:
            gen = (
                _external_webcam_stream(device_index)
                if _external_webcam_stream is not None
                else _fallback_stream_generator(device_index)
            )
            for frame_bytes in gen:
                if not self.window_is_open or self.stream_active_index != device_index:
                    break
                if not self.stream_paused:
                    if self.id_service is not None:
                        try:
                            if hasattr(self.id_service, "label_img_bytes"):
                                frame_bytes = self.id_service.label_img_bytes(frame_bytes)
                            elif hasattr(self.id_service, "label_image_bytes"):
                                frame_bytes = self.id_service.label_image_bytes(frame_bytes)
                        except Exception as e:
                            print(f"[FaceID Error]: {e}", file=sys.stderr)

                    self.sig_camera_frame.emit(frame_bytes)

                    mjpeg = self.build_mjpeg(frame=frame_bytes, duration=5.0)
                    if mjpeg is not None:
                        self.mjpegBatchReady.emit(mjpeg)

                time.sleep(0.5)
        except Exception as e:
            print(f"Webcam worker error: {e}", file=sys.stderr)

    def stop_stream(self):
        self.window_is_open = False
        self.stream_active_index = -1
        self.stream_paused = True
        self.set_off(True)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w = self.width()
        h = self.height()

        if not self.is_off and self.pixmap and not self.pixmap.isNull():
            scaled = self.pixmap.scaled(
                w - 24,
                h - 75,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            px = (w - scaled.width()) // 2
            py = 35 + ((h - 75) - scaled.height()) // 2
            painter.drawPixmap(px, py, scaled)
        else:
            painter.setPen(QPen(QColor(30, 30, 30), 1))
            for k in range(0, w + h, 25):
                painter.drawLine(k, 35, k - h, h - 35)

            painter.setPen(QPen(QColor(110, 110, 110)))
            painter.setFont(QFont("monospace", 10))
            msg = "[CAMERA FEED DISABLED / OFF]" if self.is_off else "[STANDBY]"
            painter.drawText(0, 35, w, h - 75, Qt.AlignmentFlag.AlignCenter, msg)


CameraViewportModule = WebcamWidget
