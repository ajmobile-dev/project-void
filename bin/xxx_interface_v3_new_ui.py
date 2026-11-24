#!/usr/bin/env python3
from delores_paths import document
import mimetypes
from io import BytesIO

import fitz
from PIL import Image
from _shell import *

# ---------------------------------------------------------
# Argument and Initialization Boilerplate
# ---------------------------------------------------------
try:
    text = "SYSTEM,. what time is it?"
    pattern = r"^system[^\w]*"
    re.search(pattern.lower(), text.lower())
    text = re.sub(pattern.lower(), "", text.lower())

    parser = argparse.ArgumentParser()
    parser.add_argument("-a", "--return_audio", action="store_true")
    parser.add_argument(
        "-v", "--voice", type=str, default="alba", help="system voice"
    )
    parser.add_argument(
        "-u", "--pyro_host", type=str, required=True, help="pyro url"
    )
    parser.add_argument(
        "-i",
        "--instruction_path",
        type=str,
        required=True,
        help="pyro instruction path",
    )
    parser.add_argument(
        "-mxt",
        "--max_output_tokens",
        type=int,
        required=True,
        help="max_output_tokens",
    )

    parser.add_argument(
        "-temp",
        "--temperature",
        type=float,
        required=True,
        help="temperature",
    )
    parser.add_argument("-cd", "--chat_disabled", action="store_true")
    parser.add_argument("-no_inference", "--no_inference", action="store_true")
    parser.add_argument("-df", "--pre_filters_disabled", action="store_true")
    args = parser.parse_args()
    args.voice = args.voice.lower()

    return_audio: bool = True
    do_inference: bool = not args.no_inference
    chat_enabled: bool = not args.chat_disabled
    clear_console()
except Exception as e:
    print(f"error parsing arguments: {e}")
    sys.exit(1)

import io
import json
import math
import os
from pathlib import Path
import re
import threading
import time
from _face_utils_v2 import FaceIDService
# Pre-existing system imports preserved as environment stubs

from _webcam_utils import stream
from inference_utils import *
import numpy as np
from OpenGL.GL import *
import Pyro5.api
import sounddevice as sd
from speech2textListener import (
    AudioData,
    SentenceIsolatedTranscriber,
    TranscriptionEndpoint,
)
from text2speech import *
import torch
from webcam_discovery import get_webcams



id_service: FaceIDService = FaceIDService()

# ---------------------------------------------------------
# Dynamic Personality Traits Master Configuration
# ---------------------------------------------------------
available_traits: list[str] = [
    "verbosity",
    "openness",
    "concientiousness",
    "extraversion",
    "agreeableness",
    "lustfullness",
    "sensuality",
    "sexuality",
    "oneness_with_andy",
    "emotional_attachment",
    "neuroticism",
    "aggression",
]
avaliable_traits: list[str] = available_traits  # Alias for exact naming match

# Universal Qt6 Import (PyQt6 / PySide6)
try:
    from PyQt6.QtCore import QSize, Qt, QTimer, pyqtSignal as Signal
    from PyQt6.QtGui import (
        QColor,
        QFont,
        QImage,
        QPainter,
        QPen,
        QPixmap,
        QTextCursor,
    )
    from PyQt6.QtOpenGLWidgets import QOpenGLWidget
    from PyQt6.QtWidgets import (
        QApplication,
        QComboBox,
        QFrame,
        QHBoxLayout,
        QLabel,
        QMainWindow,
        QPlainTextEdit,
        QPushButton,
        QScrollArea,
        QSizePolicy,
        QSlider,
        QVBoxLayout,
        QWidget,
    )
except ImportError:
    from PySide6.QtCore import QSize, Qt, QTimer, Signal
    from PySide6.QtGui import (
        QColor,
        QFont,
        QImage,
        QPainter,
        QPen,
        QPixmap,
        QTextCursor,
    )
    from PySide6.QtOpenGLWidgets import QOpenGLWidget
    from PySide6.QtWidgets import (
        QApplication,
        QComboBox,
        QFrame,
        QHBoxLayout,
        QLabel,
        QMainWindow,
        QPlainTextEdit,
        QPushButton,
        QScrollArea,
        QSizePolicy,
        QSlider,
        QVBoxLayout,
        QWidget,
    )




def _load_instructions(instruction_path: str | Path) -> dict:
    return json.loads(open(instruction_path, "r").read().strip())


def get_named_instructions_for(
    ai_name: str, instruction_path: str | Path
) -> list[dict]:
    _s = _load_instructions(instruction_path)
    _s.setdefault("your_designation", args.voice)
    _s.setdefault("max_output_tokens", args.max_output_tokens)
    _s.setdefault("current_time", get_llm_readable_timestamp_cleaned())
    return system_instruction(_s)


filter_system = AudioEchoFilter(similarity_threshold=0.8)
name_detector_instructions_path: str = (
    document("name_detector_consice.json")
)
name_detector_instructions = _load_instructions(name_detector_instructions_path)
name_detector_instructions.setdefault("target_name", args.voice)
name_detector_instructions = system_instruction(name_detector_instructions)

messagingInProgress: bool = False
chat_history_file = "/python/chat_history/history_0.json"

# ---------------------------------------------------------
# Stylesheet (Terminal / Dark Obsidian)
# ---------------------------------------------------------
DARK_STYLESHEET = """
QWidget {
    background-color: #000000;
    color: #e5e5e5;
    font-family: "DejaVu Sans Mono", "Liberation Mono", "Noto Sans Mono", monospace;
    font-size: 13px;
}
QFrame.panel {
    background-color: #020202;
    border: 1px solid #202020;
    border-radius: 0px;
}
QLabel.panel-title {
    color: #666666;
    font-size: 11px;
    font-weight: bold;
    letter-spacing: 1px;
    padding: 6px 10px;
}
QPlainTextEdit {
    background-color: #000000;
    color: #e5e5e5;
    border: 1px solid #202020;
    selection-background-color: #333333;
    selection-color: #ffffff;
    padding: 10px;
    font-size: 13px;
}
QSlider::groove:vertical {
    background: #0f0f0f;
    width: 6px;
    border: 1px solid #222222;
}
QSlider::sub-page:vertical {
    background: #0f0f0f;
}
QSlider::add-page:vertical {
    background: #444444;
}
QSlider::handle:vertical {
    background: #111111;
    border: 1px solid #666666;
    height: 12px;
    margin: 0 -8px;
}
QSlider::handle:vertical:hover {
    border: 1px solid #aaaaaa;
}
QComboBox {
    background-color: #0a0a0a;
    color: #e5e5e5;
    border: 1px solid #252525;
    padding: 4px 8px;
    font-size: 11px;
}
QComboBox QAbstractItemView {
    background-color: #080808;
    color: #e5e5e5;
    selection-background-color: #252525;
    border: 1px solid #252525;
}
QPushButton {
    background-color: #0d0d0d;
    color: #e5e5e5;
    border: 1px solid #252525;
    padding: 4px 10px;
    font-size: 11px;
}
QPushButton:hover {
    background-color: #1a1a1a;
    border-color: #404040;
}
QScrollBar:vertical, QScrollBar:horizontal {
    background: #050505;
    border: 1px solid #1a1a1a;
}
QScrollBar:vertical {
    width: 10px;
}
QScrollBar:horizontal {
    height: 8px;
}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {
    background: #252525;
}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {
    background: #404040;
}
"""

def extract_pdf_text(pdf_path: str, max_chars: int = 30000) -> str:
    """Extracts raw text stream across all pages in the PDF."""
    doc = fitz.open(pdf_path)
    text_parts = []

    for page_idx, page in enumerate(doc):
        page_text = page.get_text("text").strip()
        if page_text:
            text_parts.append(f"--- [PAGE {page_idx + 1}] ---\n{page_text}")

    full_document = "\n\n".join(text_parts)
    return full_document[:max_chars]
# ---------------------------------------------------------
# 3D OpenGL Isometric Spectrum Analyzer Widget
# ---------------------------------------------------------
class GLSpectrum3DWidget(QOpenGLWidget):

    ROWS = 16  # Waterfall depth
    COLS = 16  # Frequency bands

    def __init__(self, parent=None):
        super().__init__(parent)
        self.grid = np.zeros((self.ROWS, self.COLS), dtype=np.float32)
        self.front_row = np.zeros(self.COLS, dtype=np.float32)
        self.lock = threading.Lock()

        self.audio_accum = np.zeros(1024, dtype=np.float32)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._step_physics)
        self.timer.start(16)

    def initializeGL(self):
        glEnable(GL_DEPTH_TEST)
        glDepthFunc(GL_LEQUAL)
        glEnable(GL_BLEND)
        glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)
        glClearColor(0.01, 0.01, 0.01, 1.0)

    def resizeGL(self, w, h):
        glViewport(0, 0, w, h)

    def push_audio_chunk(self, chunk: np.ndarray):
        if len(chunk) == 0:
            return

        with self.lock:
            n_new = min(len(chunk), len(self.audio_accum))
            self.audio_accum = np.roll(self.audio_accum, -n_new)
            self.audio_accum[-n_new:] = chunk[:n_new]

            fft_data = np.abs(
                np.fft.rfft(self.audio_accum * np.hanning(len(self.audio_accum)))
            )
            n_fft = len(fft_data)

            log_bins = np.logspace(
                np.log10(1), np.log10(n_fft - 1), self.COLS + 1
            ).astype(int)
            new_front = np.zeros(self.COLS, dtype=np.float32)

            for c in range(self.COLS):
                start = max(0, log_bins[c])
                end = max(start + 1, log_bins[c + 1])
                band_max = np.max(fft_data[start:end])

                curve_boost = 1.0 + (c / self.COLS) * 2.5
                val = (band_max / 26.0) * curve_boost
                new_front[c] = float(np.clip(val, 0.0, 5.8))

            for c in range(self.COLS):
                if new_front[c] > self.front_row[c]:
                    self.front_row[c] = new_front[c]

    def _step_physics(self):
        with self.lock:
            self.front_row = np.maximum(0.0, self.front_row - 0.11)
            self.grid[1:, :] = self.grid[:-1, :] * 0.94
            self.grid[0, :] = self.front_row
        self.update()

    def _get_bar_color(self, row: int, col: int, height: float):
        u = col / max(1, self.COLS - 1)
        v = row / max(1, self.ROWS - 1)

        c_fl = np.array([0.00, 1.00, 0.45], dtype=np.float32)
        c_fr = np.array([0.00, 0.85, 1.00], dtype=np.float32)
        c_bl = np.array([0.88, 0.12, 0.75], dtype=np.float32)
        c_br = np.array([0.15, 0.35, 1.00], dtype=np.float32)

        c_front = (1.0 - u) * c_fl + u * c_fr
        c_back = (1.0 - u) * c_bl + u * c_br
        base = (1.0 - v) * c_front + v * c_back

        h_boost = min(0.35, height * 0.07)
        base = np.clip(base + h_boost, 0.0, 1.0)
        return base

    def paintGL(self):
        glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)

        w = self.width()
        h = self.height()
        aspect = max(1.0, w / max(1.0, h))

        glMatrixMode(GL_PROJECTION)
        glLoadIdentity()
        zoom = 6.6
        glOrtho(
            -zoom * aspect,
            zoom * aspect,
            -zoom * 0.85,
            zoom * 1.35,
            -100.0,
            100.0,
        )

        glMatrixMode(GL_MODELVIEW)
        glLoadIdentity()

        glRotatef(30.0, 1.0, 0.0, 0.0)
        glRotatef(45.0, 0.0, 1.0, 0.0)

        spacing = 0.85
        total_w = self.COLS * spacing
        total_d = self.ROWS * spacing
        glTranslatef(-total_w / 2.0, -1.2, -total_d / 2.0)

        glLineWidth(1.0)
        glColor4f(0.04, 0.14, 0.18, 0.5)
        for r in range(self.ROWS + 1):
            z = r * spacing
            glBegin(GL_LINES)
            glVertex3f(0.0, 0.0, z)
            glVertex3f(total_w, 0.0, z)
            glEnd()

        for c in range(self.COLS + 1):
            x = c * spacing
            glBegin(GL_LINES)
            glVertex3f(x, 0.0, 0.0)
            glVertex3f(x, 0.0, total_d)
            glEnd()

        with self.lock:
            g = self.grid.copy()

        bar_w = 0.62
        bar_d = 0.62

        for r in range(self.ROWS - 1, -1, -1):
            for c in range(self.COLS):
                val = g[r, c]
                if val <= 0.02:
                    continue

                x = c * spacing
                z = r * spacing
                y = val

                col = self._get_bar_color(r, c, val)

                glColor4f(
                    min(1.0, col[0] * 1.25),
                    min(1.0, col[1] * 1.25),
                    min(1.0, col[2] * 1.25),
                    1.0,
                )
                glBegin(GL_QUADS)
                glVertex3f(x, y, z)
                glVertex3f(x + bar_w, y, z)
                glVertex3f(x + bar_w, y, z + bar_d)
                glVertex3f(x, y, z + bar_d)
                glEnd()

                glColor4f(col[0] * 0.90, col[1] * 0.90, col[2] * 0.90, 1.0)
                glBegin(GL_QUADS)
                glVertex3f(x, 0.0, z + bar_d)
                glVertex3f(x + bar_w, 0.0, z + bar_d)
                glVertex3f(x + bar_w, y, z + bar_d)
                glVertex3f(x, y, z + bar_d)
                glEnd()

                glColor4f(col[0] * 0.72, col[1] * 0.72, col[2] * 0.72, 1.0)
                glBegin(GL_QUADS)
                glVertex3f(x + bar_w, 0.0, z + bar_d)
                glVertex3f(x + bar_w, 0.0, z)
                glVertex3f(x + bar_w, y, z)
                glVertex3f(x + bar_w, y, z + bar_d)
                glEnd()

                glColor4f(col[0] * 0.60, col[1] * 0.60, col[2] * 0.60, 1.0)
                glBegin(GL_QUADS)
                glVertex3f(x, 0.0, z)
                glVertex3f(x, 0.0, z + bar_d)
                glVertex3f(x, y, z + bar_d)
                glVertex3f(x, y, z)
                glEnd()


# ---------------------------------------------------------
# Webcam & Drop Target Widgets
# ---------------------------------------------------------
class WebcamWidget(QFrame):

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("class", "panel")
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


class DropAreaWidget(QFrame):
    files_dropped = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("class", "panel")
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [
            url.toLocalFile()
            for url in event.mimeData().urls()
            if url.isLocalFile()
        ]
        if paths:
            self.files_dropped.emit(paths)
        event.acceptProposedAction()


# ---------------------------------------------------------
# Main UI Platform Implementation
# ---------------------------------------------------------
class UIModelClient(QMainWindow):
    sig_update_text = Signal(str)
    sig_camera_frame = Signal(bytes)
    sig_audio_chunk = Signal(np.ndarray)

    def __init__(self, json_path: str, pyro_host: str):
        super().__init__()
        self.json_path = os.path.abspath(json_path)
        self.pyro_host = pyro_host

        # Master dynamic trait list configuration
        self.available_traits: list[str] = list(available_traits)
        self.json_data = None
        self.personality_data: dict[str, int] = {}
        self.load_data()

        # Fixed Window Metrics
        self.setFixedSize(1385, 946)
        self.setWindowTitle("INFERENCE ENGINE PARAMETER INTERFACE PLATFORM")
        self.setStyleSheet(DARK_STYLESHEET)
        self.motion_jpeg_buffer: list[bytes] = []

        # Context State
        self.dropped_files = []
        self.camera_list: list[tuple[str, int]] = get_webcams()
        self.active_stream = None
        self.stream_active_index = -1
        self.stream_paused = False

        # Slider tracking maps
        self.slider_labels: dict[str, QLabel] = {}
        self.slider_widgets: dict[str, QSlider] = {}

        # Build UI Architecture
        self.init_ui()

        # Connect Thread-safe Signals
        self.sig_update_text.connect(self._on_text_received)
        self.sig_camera_frame.connect(self.webcam_viewport.set_frame)
        self.sig_audio_chunk.connect(self.spectrum_3d.push_audio_chunk)

    def load_data(self):
        """Dynamically builds and populates personality_data using available_traits

        without fixed or hardcoded trait lists.
        """
        if not os.path.exists(self.json_path):
            # Dynamically initialize default (50%) for all configured available_traits
            self.personality_data = {
                trait: 50 for trait in self.available_traits
            }
            self.save_data()
            return

        try:
            with open(self.json_path, "r") as f:
                content = f.read()
            self.json_data = json.loads(content)
            raw_traits = (
                self.json_data.get("personality", {})
                .get("adopt", {})
                .get("traits", {})
            )

            # Dynamically load from JSON, gracefully falling back to defaults
            self.personality_data = {}
            for trait in self.available_traits:
                raw_val = raw_traits.get(trait, 50)
                try:
                    self.personality_data[trait] = int(float(raw_val))
                except (ValueError, TypeError):
                    self.personality_data[trait] = 50

            # Assimilate any extra custom traits discovered in the JSON file
            for trait, raw_val in raw_traits.items():
                if trait not in self.personality_data:
                    if trait not in self.available_traits:
                        self.available_traits.append(trait)
                    try:
                        self.personality_data[trait] = int(float(raw_val))
                    except (ValueError, TypeError):
                        self.personality_data[trait] = 50

        except Exception as e:
            raise e

    def save_data(self):
        """Dynamically persists the current personality_data map to JSON."""
        if self.json_data is None:
            self.json_data = {"personality": {"adopt": {}}}
        if "personality" not in self.json_data:
            self.json_data["personality"] = {"adopt": {}}
        if "adopt" not in self.json_data["personality"]:
            self.json_data["personality"]["adopt"] = {}

        self.json_data["personality"]["adopt"]["traits"] = self.personality_data
        try:
            with open(self.json_path, "w") as f:
                json.dump(self.json_data, f, indent=4)
        except IOError as e:
            print(f"Failed to update file: {e}", file=sys.stderr)

    def add_trait(self, trait_name: str, default_val: int = 50):
        """Programmatic interface to dynamically register a new trait in the live EQ."""
        clean_trait = trait_name.strip().lower()
        if clean_trait and clean_trait not in self.personality_data:
            if clean_trait not in self.available_traits:
                self.available_traits.append(clean_trait)
            self.personality_data[clean_trait] = max(
                0, min(100, int(default_val))
            )
            self.save_data()
            self._build_trait_sliders()

    def _build_trait_sliders(self):
        """Dynamically constructs or refreshes all personality sliders in the EQ panel."""
        # Clear existing slider elements cleanly
        while self.sliders_layout.count():
            item = self.sliders_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                while item.layout().count():
                    sub_item = item.layout().takeAt(0)
                    if sub_item.widget():
                        sub_item.widget().deleteLater()

        self.slider_labels.clear()
        self.slider_widgets.clear()

        # Dynamically instantiate vertical EQ slider channel strips
        for trait, val in self.personality_data.items():
            col = QVBoxLayout()
            col.setAlignment(Qt.AlignmentFlag.AlignCenter)
            col.setSpacing(6)

            tag = QLabel(trait.upper()[:4])
            tag.setStyleSheet(
                "color: #666666; font-size: 10px; font-weight: bold;"
            )
            tag.setToolTip(trait.upper())
            col.addWidget(tag, alignment=Qt.AlignmentFlag.AlignCenter)

            slider = QSlider(Qt.Orientation.Vertical)
            slider.setRange(0, 100)
            slider.setValue(val)
            slider.valueChanged.connect(
                lambda v, t=trait: self._on_slider_changed(t, v)
            )
            col.addWidget(slider, alignment=Qt.AlignmentFlag.AlignCenter)

            val_lbl = QLabel(f"{val}%")
            val_lbl.setStyleSheet("color: #cccccc; font-size: 10px;")
            self.slider_labels[trait] = val_lbl
            self.slider_widgets[trait] = slider
            col.addWidget(val_lbl, alignment=Qt.AlignmentFlag.AlignCenter)

            self.sliders_layout.addLayout(col)

    def init_ui(self):
        root = QWidget(self)
        self.setCentralWidget(root)
        main_layout = QVBoxLayout(root)
        main_layout.setContentsMargins(25, 20, 25, 20)
        main_layout.setSpacing(18)

        # =========================================================
        # 1. UPPER DECK: [ Left: Chat & Traits ] | [ Right: 3D Visualizer ]
        # =========================================================
        top_section = QHBoxLayout()
        top_section.setSpacing(18)

        left_col = QVBoxLayout()
        left_col.setSpacing(18)

        # 1A. Chat Text Panel (Top-Left, 240px tall)
        chat_frame = QFrame()
        chat_frame.setProperty("class", "panel")
        chat_frame.setFixedHeight(240)
        c_layout = QVBoxLayout(chat_frame)
        c_layout.setContentsMargins(10, 8, 10, 10)

        c_title = QLabel("INFERENCE CONTEXT BUILDER // SYSTEM DIALOGUE STREAM")
        c_title.setProperty("class", "panel-title")
        c_layout.addWidget(c_title)

        self.chat_edit = QPlainTextEdit()
        self.chat_edit.setReadOnly(True)
        c_layout.addWidget(self.chat_edit)
        left_col.addWidget(chat_frame)

        # 1B. Persona Traits EQ (Bottom-Left, 210px tall)
        persona_frame = QFrame()
        persona_frame.setProperty("class", "panel")
        persona_frame.setFixedHeight(210)
        p_layout = QVBoxLayout(persona_frame)
        p_layout.setContentsMargins(10, 8, 10, 10)

        p_title = QLabel("CORE PERSONA TRAIT EQUALIZATION MATRIX")
        p_title.setProperty("class", "panel-title")
        p_layout.addWidget(p_title)

        # Dynamic scroll wrapper ensures any number of traits fit cleanly
        sliders_scroll = QScrollArea()
        sliders_scroll.setWidgetResizable(True)
        sliders_scroll.setStyleSheet("border: none; background: transparent;")
        sliders_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        sliders_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )

        self.sliders_container = QWidget()
        self.sliders_layout = QHBoxLayout(self.sliders_container)
        self.sliders_layout.setContentsMargins(15, 5, 15, 5)
        self.sliders_layout.setSpacing(14)
        self.sliders_layout.setAlignment(Qt.AlignmentFlag.AlignLeft)

        # Build dynamic sliders from personality_data
        self._build_trait_sliders()

        sliders_scroll.setWidget(self.sliders_container)
        p_layout.addWidget(sliders_scroll)
        left_col.addWidget(persona_frame)

        top_section.addLayout(left_col, 1)

        # 1C. Large 3D OpenGL Isometric Spectrum Analyzer (Right, 468px tall)
        vis_frame = QFrame()
        vis_frame.setProperty("class", "panel")
        vis_frame.setFixedHeight(468)
        vis_layout = QVBoxLayout(vis_frame)
        vis_layout.setContentsMargins(10, 8, 10, 10)

        vis_title = QLabel("LIVE 3D SPECTRUM ANALYZER // HARMONIC MATRIX")
        vis_title.setProperty("class", "panel-title")
        vis_layout.addWidget(vis_title)

        self.spectrum_3d = GLSpectrum3DWidget()
        vis_layout.addWidget(self.spectrum_3d)

        top_section.addWidget(vis_frame, 1)
        main_layout.addLayout(top_section)

        # =========================================================
        # 2. LOWER DECK: [ Left: Webcam ] | [ Right: Context Docs ]
        # =========================================================
        bot_section = QHBoxLayout()
        bot_section.setSpacing(18)

        # 2A. Webcam Viewport (Bottom-Left)
        self.webcam_viewport = WebcamWidget()
        w_layout = QVBoxLayout(self.webcam_viewport)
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
        self.cam_combo = QComboBox()
        self.cam_combo.addItem("SELECT CAM: OFF", -1)
        for name, idx in self.camera_list:
            self.cam_combo.addItem(f"{name[:14]} ({idx})", idx)
        self.cam_combo.currentIndexChanged.connect(self._on_cam_selection_changed)
        w_ctrls.addWidget(self.cam_combo)
        w_ctrls.addStretch()
        w_layout.addLayout(w_ctrls)
        bot_section.addWidget(self.webcam_viewport, 1)

        # 2B. Context Documents Target (Bottom-Right)
        self.docs_pane = DropAreaWidget()
        d_layout = QVBoxLayout(self.docs_pane)
        d_layout.setContentsMargins(10, 8, 10, 10)

        d_title = QLabel("CONTEXT DOCS ARCHIVE RESOURCE TARGET")
        d_title.setProperty("class", "panel-title")
        d_layout.addWidget(d_title)

        self.docs_scroll = QScrollArea()
        self.docs_scroll.setWidgetResizable(True)
        self.docs_scroll.setStyleSheet("border: none; background: transparent;")

        self.docs_container = QWidget()
        self.docs_container_layout = QVBoxLayout(self.docs_container)
        self.docs_container_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.docs_container_layout.setSpacing(6)

        self.empty_msg = QLabel("DRAG & DROP REFERENCE FILES HERE")
        self.empty_msg.setStyleSheet("color: #444444; font-size: 11px;")
        self.empty_msg.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.docs_container_layout.addWidget(self.empty_msg)

        self.docs_scroll.setWidget(self.docs_container)
        d_layout.addWidget(self.docs_scroll)
        self.docs_pane.files_dropped.connect(self._on_files_dropped)

        bot_section.addWidget(self.docs_pane, 1)
        main_layout.addLayout(bot_section)

    def _on_slider_changed(self, trait: str, val: int):
        self.personality_data[trait] = val
        if trait in self.slider_labels:
            self.slider_labels[trait].setText(f"{val}%")
        self.save_data()

    def _on_text_received(self, text: str):
        self.chat_edit.appendPlainText(text)
        self.chat_edit.moveCursor(QTextCursor.MoveOperation.End)

    def update_text(self, name:str ,text: str):
        self.sig_update_text.emit(f"{name}: {text}\n")

    def clear_text(self):
        self.chat_edit.clear()

    def get_contents(self) -> list:
        return list(self.dropped_files)

    def clear_documents(self):
        self.dropped_files.clear()
        self._refresh_doc_list()

    def _on_files_dropped(self, paths: list):
        for p in paths:
            norm = os.path.abspath(p)
            if norm not in self.dropped_files:
                self.dropped_files.append(norm)
                global do_inference

                mime_type, encoding = mimetypes.guess_type(norm)



                if do_inference:
                    def obj_inference(_path):
                        with Pyro5.api.Proxy(self.pyro_host) as proxy:
                            print( ... )

                            if "image" in mime_type:
                                input_image = Image.open(_path)
                                input_image.thumbnail((512, 512), Image.Resampling.LANCZOS)
                                image_type = input_image.format if input_image.format else "JPEG"

                                # 3. Convert the image to bytes using its actual structural format
                                buffer = BytesIO()
                                input_image.save(buffer, format=image_type)
                                image_bytes = buffer.getvalue()
                                # Print out your type for debugging verification
                                print(f"Propagating image payload format: {image_type.lower()}")
                                model_output = proxy.image_inference(prompt="Describe the photo you see in detail.", image_bytes=image_bytes)
                                description = model_output["choices"][0]["message"]["content"]
                                add_vision_entry(model_output["choices"][0]["message"])
                                self.update_text(args.voice,description)

                            elif "pdf" in mime_type:
                                pdf_text = extract_pdf_text(self.dropped_files[0])

                                payload = [
                                    {
                                        "role": "developer",
                                        "content": (
                                            "The user has loaded reference document:"
                                            f" {os.path.basename(_path)}\n\nDOCUMENT"
                                            f" CONTENTS:\n{pdf_text}"
                                        ),
                                    },
                                    {"role": "user", "content": "Read and analyze this document."},
                                ]

                                add_chat_entry("reference_document",

                                    {
                                        "file_path": os.path.basename(_path),
                                        "content": (
                                            #"Reference document:"
                                            #f" {os.path.basename(_path)}\n\nDOCUMENT"
                                            f" CONTENTS:\n{pdf_text}"
                                        ),
                                    }
                                )
                                model_output = proxy.inference_and_get_response_object(payload, 250)
                                response = model_output["choices"][0]["message"]
                                description = response["content"]
                                self.update_text(args.voice, description)
                                add_chat_entry(args.voice,response)


                            #model_output = proxy.image_inference("Describe the image in great detail.", _bytes)
                            #model_output = proxy.image_inference("Describe the image in great detail.", _bytes)
                    threading.Thread(target=obj_inference, args=(norm,), daemon=True).start()






        self._refresh_doc_list()

    def _refresh_doc_list(self):
        while self.docs_container_layout.count():
            item = self.docs_container_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        if not self.dropped_files:
            self.docs_container_layout.addWidget(self.empty_msg)
            self.empty_msg.setVisible(True)
        else:
            for filepath in self.dropped_files:
                row = QFrame()
                row.setStyleSheet("background-color: #080808; border: 1px solid #1a1a1a; padding: 4px;")
                row_layout = QHBoxLayout(row)
                row_layout.setContentsMargins(8, 2, 8, 2)

                fname = os.path.basename(filepath)
                lbl = QLabel(f">> {fname.upper()}")
                lbl.setStyleSheet("color: #cccccc; font-size: 11px;")
                row_layout.addWidget(lbl)
                row_layout.addStretch()

                del_btn = QPushButton("X")
                del_btn.setFixedSize(22, 22)
                del_btn.setStyleSheet("background-color: #260c0c; color: #ff5555; border: 1px solid #441111;")
                del_btn.clicked.connect(lambda _, fp=filepath: self._remove_doc(fp))
                row_layout.addWidget(del_btn)

                self.docs_container_layout.addWidget(row)

    def _remove_doc(self, filepath: str):
        if filepath in self.dropped_files:
            self.dropped_files.remove(filepath)
            self._refresh_doc_list()

    def build_mjpeg(self, frame: bytes, duration: int, frames_per_second:int) -> bytes | None:
        """Accumulate JPEG frames up to `duration` (frame count).
        Returns the sequentially stitched MJPEG stream in bytes once the threshold
        is met and resets the buffer; otherwise returns None.
        """
        self.motion_jpeg_buffer.append(frame)

        # Check if we have accumulated enough frames to meet the duration
        if int(len(self.motion_jpeg_buffer)/frames_per_second) < duration:
            return None

        # Sequentially stitch together the JPEG frames into an MJPEG stream
        mjpeg_data = b"".join(self.motion_jpeg_buffer)
        # Clear and reset the buffer for the next batch
        self.motion_jpeg_buffer.clear()

        return mjpeg_data


    def periodic_task(self,stop_event, interval_seconds, frame_bytes):
        # Run until the main program signals to stop
        while not stop_event.is_set():
            print(f"Task executed at {time.strftime('%X')}")
            # Perform your core logic here
            with Pyro5.api.Proxy(self.pyro_host) as proxy:
                print("image inferencing", self.pyro_host)
                model_output = proxy.image_inference(prompt="Describe the photo you see in detail.", motion_jpeg=frame_bytes, max_frames=30)
                print(model_output)
            # Wait for the interval OR until stop_event is set
            # returns True if event is set, False if timeout expires
            stop_event.wait(timeout=interval_seconds)

    def _camera_stream_worker(self, device_index: int):
        try:
            generator = stream(device_index)
            for frame_bytes in generator:
                if self.stream_active_index != device_index:
                    break
                if not self.stream_paused:
                    frame_bytes = id_service.label_img_bytes(frame_bytes)
                    self.sig_camera_frame.emit(frame_bytes)

                    global do_inference

                    if do_inference:

                        mjpeg = self.build_mjpeg(frame=frame_bytes, duration=5, frames_per_second=30)
                        if mjpeg is not None:

                            def mjpeg_inference(mjpeg):
                                with Pyro5.api.Proxy(self.pyro_host) as proxy:
                                    print(
                                        f"video inferencing [mjpeg size: {len(mjpeg)} bytes] ->"
                                        f" {self.pyro_host}"
                                    )

                                    # Call positionally: (prompt, motion_jpeg, max_frames)
                                    model_output = proxy.video_inference(
                                        "Describe who you see in the video. Use the name of the person you are refering to. What they are doing?", mjpeg, 30
                                    )

                                    add_vision_entry(model_output["choices"][0]["message"] )
                            threading.Thread(target=mjpeg_inference, args=(mjpeg,) , daemon=True).start()

                time.sleep(0.01)
        except Exception as e:
            print(f"Webcam worker error: {e}", file=sys.stderr)

    def _on_cam_selection_changed(self, index: int):
        dev_idx = self.cam_combo.currentData()
        self.stream_active_index = dev_idx
        self.stream_paused = False

        if dev_idx == -1:
            self.webcam_viewport.set_off(True)
            self.pause_btn.setVisible(False)
            self.w_status_lbl.setText("LIVE WEBCAM FEED // VIEWPORT: OFF")
            self.active_stream = None
        else:
            self.webcam_viewport.set_off(False)
            self.pause_btn.setVisible(True)
            self.pause_btn.setText("PAUSE")
            self.w_status_lbl.setText(f"LIVE WEBCAM FEED // DEV {dev_idx}: ACTIVE")
            t = threading.Thread(target=self._camera_stream_worker, args=(dev_idx,), daemon=True)
            self.active_stream = t
            t.start()

    def _toggle_pause(self):
        self.stream_paused = not self.stream_paused
        self.webcam_viewport.set_paused(self.stream_paused)
        self.pause_btn.setText("RESUME" if self.stream_paused else "PAUSE")

    def play_audio(self, audio_arr: np.ndarray, sample_rate: int):
        def _playback_pipeline():
            try:
                data_float = audio_arr.astype(np.float32) if audio_arr.dtype != np.float32 else audio_arr
                block_size = 256
                total_frames = len(data_float)
                mute(True)
                with sd.OutputStream(samplerate=sample_rate, channels=1, blocksize=block_size,
                                     dtype='float32') as stream_out:
                    for start_idx in range(0, total_frames, block_size):
                        end_idx = min(start_idx + block_size, total_frames)
                        chunk = data_float[start_idx:end_idx]
                        if len(chunk) == 0:
                            break
                        if len(chunk) < block_size:
                            padded = np.zeros(block_size, dtype=np.float32)
                            padded[:len(chunk)] = chunk
                            chunk = padded

                        stream_out.write(chunk)
                        self.sig_audio_chunk.emit(chunk)

                self.sig_audio_chunk.emit(np.zeros(block_size, dtype=np.float32))
            except Exception as ex:
                print(f"[Audio Error]: {ex}", file=sys.stderr)

        try:
            play = threading.Thread(target=_playback_pipeline, daemon=False)
            play.start()
            play.join()
        except RuntimeError as e:
            print(e)
            mute(False)

    def play_audio_tensor(self, audio_tensor: torch.Tensor, sample_rate: int):
        try:
            arr = audio_tensor.detach().cpu().numpy().flatten()
            self.play_audio(arr, sample_rate)
        except Exception as ex:
            print(f"[Audio Tensor Error]: {ex}", file=sys.stderr)

    def process(self, user_input: str, audio_data: AudioData) -> None:
        global chat_enabled, do_inference, messagingInProgress
        user_input = user_input.lower().strip()
        print_blue("user_input = user_input.lower().strip()")

        while messagingInProgress:
            time.sleep(1)
        messagingInProgress = True
        mute(True)
        try:
            if len(user_input.strip()) > 0:
                if remove_punctuations(user_input).lower().strip() == "exit":
                    os._exit(0)

                if remove_punctuations(user_input) == "clear chat history":
                    chat.clear()
                    vision.clear()
                    rm(chat_history_file)
                    speak("Confirmed... the chat history has been cleared", args.voice, 0.035)
                    return

                if not filter_system.should_discard_stt(user_input):
                    _payload_ = get_named_instructions_for(args.voice, args.instruction_path)
                    if do_inference and Path(chat_history_file).is_file():
                        with open(chat_history_file, "r", encoding="utf-8") as file:
                            chat.clear()
                            chat.extend(json.load(file))

                    _payload_.append({"role": "developer", "content": json.dumps({"current_time": get_llm_readable_timestamp_cleaned()})})

                    system_memory: dict = {
                        "chat_history": chat
                        , "vision_history": vision

                    }
                    _payload_.append({"role": "developer", "content": json.dumps({"system_memory": system_memory})})


                    self.update_text("user",user_input)
                    user_input_json = user_message(user_input)
                    _payload_.append(user_input_json)
                    if do_inference:
                        user_input_json = add_chat_entry("user", user_input_json)

                    if do_inference:
                        _i = time.time()
                        with Pyro5.api.Proxy(self.pyro_host) as proxy:
                            if args.return_audio:
                                audio_data, sample_rate, response = proxy.inference_and_get_response_and_voice_objects(
                                    messages=_payload_, voice=args.voice, max_new_tokens=args.max_output_tokens, temperature=args.temperature
                                )
                                printTotalRuntime(_i, "inference_and_get_response_and_voice_objects")

                                response = response["choices"][0]["message"]
                                model_text_response = str(response["content"]).strip().lower()
                                if "-ignored-" in model_text_response.lower():
                                    add_chat_entry("background_noise", user_input_json)
                                    return
                                else:
                                    add_chat_entry(args.voice, response)
                                    self.update_text(args.voice,model_text_response)
                                    filter_system.register_tts_output(model_text_response)
                                    self.play_audio_tensor(
                                        audio_data if isinstance(audio_data, torch.Tensor) else torch.tensor(
                                            audio_data),
                                        sample_rate
                                    )
                            else:
                                response = proxy.inference_and_get_response_object(_payload_, args.max_output_tokens)
                                printTotalRuntime(_i, "inference_and_get_response_object")
                                response = response["choices"][0]["message"]
                                model_text_response = str(response["content"]).strip().lower()
                                if "-ignored-" in model_text_response.lower():
                                    add_chat_entry("background_noise", user_input_json)
                                    return
                                else:
                                    add_chat_entry(args.voice, response)
                                    self.update_text(args.voice,model_text_response)
                                    filter_system.register_tts_output(model_text_response)
                                    audio_data: tuple[Tensor | list, int, str] = getaudio_bytearray(model_text_response,
                                                                                                    args.voice)
                                    self.play_audio_tensor(audio_data[0], audio_data[1])

                        if len(chat) > 0:
                            mkdir(Path(chat_history_file).parent)
                            print(json.dumps(chat, indent=4), file=open(chat_history_file, "w"))
                else:
                    print(in_red(f"[system echo <<{user_input}>> is ignored]."))
        except Exception as e:
            raise e
        finally:
            mute(False)
            messagingInProgress = False


# Register with TranscriptionEndpoint to eliminate metaclass conflicts
try:
    TranscriptionEndpoint.register(UIModelClient)
except Exception:
    pass

# ---------------------------------------------------------
# Orchestration Execution Context (Native Wayland Loop)
# ---------------------------------------------------------
if __name__ == "__main__":
    qt_app = QApplication(sys.argv)

    _app = UIModelClient(args.instruction_path, args.pyro_host)
    _app.show()

    transcriber = SentenceIsolatedTranscriber(model_name="tiny.en", endpoint=_app)
    mute(False)

    transcriber_thread = threading.Thread(target=transcriber.start, daemon=True)
    transcriber_thread.start()

    sys.exit(qt_app.exec())
