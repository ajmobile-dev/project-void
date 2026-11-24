#!/usr/bin/env python3

from delores_paths import document
from io import BytesIO
import math
import mimetypes
from _face_utils_v2 import FaceIDService
# Pre-existing system imports preserved as environment stubs
from _webcam_utils import stream
import fitz
from OpenGL.GL import *
from PIL import Image
import Pyro5.api
from inference_utils import *
import sounddevice as sd
from speech2textListener import (
    AudioData,
    SentenceIsolatedTranscriber,
    TranscriptionEndpoint,
)

import torch
from webcam_discovery import get_webcams

# ---------------------------------------------------------
# Argument and Initialization Boilerplate
# ---------------------------------------------------------
try:
    text = "SYSTEM,. what time is it?"
    pattern = r"^system[^\w]*"
    re.search(pattern.lower(), text.lower())
    text = re.sub(pattern.lower(), "", text.lower())

    parser = argparse.ArgumentParser()
    parser.add_argument("-audio_input", "--audio_input", action="store_true")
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
        default=150,
        help="max_output_tokens",
    )
    parser.add_argument(
        "-temp",
        "--temperature",
        type=float,
        default=0.55,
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

id_service: FaceIDService = FaceIDService()

EMOTION_PRESETS = {
    "neutral": {"temperature": 0.72, "speed": 1.00, "top_p": 0.85},
    "happy": {"temperature": 0.85, "speed": 1.08, "top_p": 0.90},
    "excited": {"temperature": 0.90, "speed": 1.14, "top_p": 0.92},
    "sad": {"temperature": 0.55, "speed": 0.88, "top_p": 0.75},
    "angry": {"temperature": 0.90, "speed": 1.16, "top_p": 0.85},
    "calm": {"temperature": 0.60, "speed": 0.92, "top_p": 0.80},
}

# ---------------------------------------------------------
# Dynamic Personality Traits Master Configuration
# ---------------------------------------------------------
available_traits: list[str] = [
    "verbosity",
    "openness",
    "concientiousness",
    "extraversion",
    "agreeableness",
    "neuroticism",
    "aggression",
]
avaliable_traits: list[str] = available_traits  # Alias for exact naming match

# Universal Qt6 Import (PyQt6 / PySide6)
try:
    from PyQt6.QtCore import QSize, Qt, QTimer, pyqtSignal as Signal
    from PyQt6.QtGui import (
        QCloseEvent,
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
        QCloseEvent,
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
    color: #00e5ff;
    font-size: 11px;
    font-weight: bold;
    letter-spacing: 1px;
    padding: 6px 10px;
}
QPlainTextEdit {
    background-color: transparent;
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
# Procedural 3D Fallback Mesh Generator
# ---------------------------------------------------------
def generate_procedural_head(
    rings: int = 34, sectors: int = 42
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    vertices = []
    jaw_weights = []
    for r in range(rings):
        v = r / (rings - 1)
        y = 1.0 - 2.1 * v
        if y > 0.3:
            rad = math.sqrt(max(0.01, 1.0 - ((y - 0.3) / 0.75) ** 2)) * 0.78
            z_bias = 0.0
        elif y > -0.5:
            rad = 0.74 - (0.3 - y) * 0.18
            z_bias = 0.08
        else:
            rad = 0.58 - (-0.5 - y) * 0.45
            z_bias = -0.05

        for s in range(sectors):
            u = s / sectors
            angle = u * 2.0 * math.pi
            x = math.sin(angle) * rad * 0.90
            z = (math.cos(angle) * rad * 1.05) + z_bias
            jaw_weight = 0.0
            if z > 0.0:
                front_fac = max(0.0, math.cos(angle))
                eye_dist = math.sqrt(
                    (abs(x) - 0.28) ** 2 + ((y - 0.22) * 1.6) ** 2
                )
                if eye_dist < 0.22:
                    z -= math.cos(eye_dist / 0.22 * (math.pi / 2)) * 0.16
                if -0.08 < y < 0.28 and abs(x) < 0.14:
                    nose_h = (1.0 - abs(x) / 0.14) * 0.22
                    z += math.sin((y + 0.08) / 0.36 * math.pi) * nose_h
                if -0.26 < y < -0.16 and abs(x) < 0.18:
                    jaw_weight = (1.0 - abs(x) / 0.18) * 0.85
                if -0.58 < y < -0.32 and abs(x) < 0.20:
                    jaw_weight = 1.0
                if y < -0.16 and front_fac > 0.3:
                    jaw_weight = max(
                        jaw_weight, min(1.0, (-0.16 - y) * 2.2 * front_fac)
                    )
            vertices.append([x, y, z])
            jaw_weights.append(jaw_weight)

    vertices = np.array(vertices, dtype=np.float32)
    jaw_weights = np.array(jaw_weights, dtype=np.float32)

    edges = []
    for r in range(rings):
        for s in range(sectors):
            cur = r * sectors + s
            next_s = r * sectors + ((s + 1) % sectors)
            edges.append([cur, next_s])
            if r < rings - 1:
                next_r = (r + 1) * sectors + s
                edges.append([cur, next_r])

    edges = np.array(edges, dtype=np.uint32)
    return vertices, edges, jaw_weights


# -----------------------------------------------------------------------------
# Calibrated Wavefront .OBJ 3D Model Parser for DELORES
# -----------------------------------------------------------------------------
def load_delores_obj(
    filepath: str,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Parses and custom-calibrates the Delores OBJ bust:

    - Exact mouth & jaw coordinates: Y in [-0.45, 0.02]
    - Isolated synth eye clusters: Y in [0.18, 0.38]
    - Collar and shoulders locked with 0 weight.
    """
    raw_verts = []
    edges_set = set()

    with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            if line.startswith("v "):
                parts = line.strip().split()
                raw_verts.append(
                    [float(parts[1]), float(parts[2]), float(parts[3])]
                )
            elif line.startswith("f "):
                parts = line.strip().split()[1:]
                face_idx = [int(p.split("/")[0]) - 1 for p in parts]
                for i in range(len(face_idx)):
                    i1 = face_idx[i]
                    i2 = face_idx[(i + 1) % len(face_idx)]
                    edges_set.add((min(i1, i2), max(i1, i2)))

    verts = np.array(raw_verts, dtype=np.float32)
    edges = np.array(list(edges_set), dtype=np.uint32)

    # 1. Normalize and center into unit cube [-1.0, 1.0]
    min_pt = verts.min(axis=0)
    max_pt = verts.max(axis=0)
    center = (min_pt + max_pt) * 0.5
    scale = (max_pt - min_pt).max()

    verts = (verts - center) / (scale * 0.5)

    # 2. Calibrate Jaw Speech Weights & Glowing Eye Nodes
    jaw_weights = np.zeros(len(verts), dtype=np.float32)
    eye_mask = np.zeros(len(verts), dtype=bool)

    for i, (x, y, z) in enumerate(verts):
        # Eyes: Y in [0.18, 0.38], |X| in [0.12, 0.38], front face Z > 0.05
        if 0.18 < y < 0.38 and 0.12 < abs(x) < 0.38 and z > 0.05:
            eye_mask[i] = True

        # 🌟 EXACT LOWER LIP & JAW GEOMETRY
        # Peak weight at lower lip/chin (y ~ -0.16), tapering up to upper lip and down to neck
        if -0.45 < y < 0.02 and abs(x) < 0.32 and z > -0.05:
            # Concentric falloff from lower lip center
            y_dist = abs(y - (-0.16))
            y_fac = max(0.0, 1.0 - (y_dist / 0.24))
            x_fac = max(0.0, 1.0 - (abs(x) / 0.32))
            jaw_weights[i] = (y_fac**1.5) * (x_fac**1.5)

    return verts, edges, jaw_weights, eye_mask


class GLWireframeAvatarWidget(QOpenGLWidget):

    def __init__(
        self,
        obj_path: str = "/python/3d_obj/delores.obj",
        alt_path: str = "/python/3d_obj/delores.txt",
        parent=None,
    ):
        super().__init__(parent)
        self.obj_path = obj_path if os.path.exists(obj_path) else alt_path

        if os.path.exists(self.obj_path):
            print(f"[3D AVATAR] Loading Delores 3D mesh from: {self.obj_path}")
            (
                self.base_vertices,
                self.edges,
                self.jaw_weights,
                self.eye_mask,
            ) = load_delores_obj(self.obj_path)
            print(
                f"[3D AVATAR] Loaded: {len(self.base_vertices):,} verts |"
                f" {int((self.jaw_weights > 0.1).sum())} articulating mouth"
                " vertices."
            )
        else:
            self.base_vertices, self.edges, self.jaw_weights = (
                generate_procedural_head()
            )
            self.eye_mask = np.zeros(len(self.base_vertices), dtype=bool)

        self.deformed_vertices = self.base_vertices.copy()

        # Speech envelope
        self.speech_energy = 0.0
        self.target_energy = 0.0
        self.glow_intensity = 1.35

        # 3D Orbit Framing
        self.rot_x = 2.0
        self.rot_y = 0.0
        self.last_mouse_pos = None

        self.time = 0.0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._animation_tick)
        self.timer.start(16)  # 60 FPS

    def set_speech_energy(self, energy: float):
        self.target_energy = max(0.0, min(1.0, float(energy)))

    def push_audio_chunk(self, chunk: np.ndarray):
        """Audio-Envelope Follower: boosts vocal frequencies and holds syllables cleanly."""
        if len(chunk) == 0:
            return

        rms = float(np.sqrt(np.mean(chunk**2)))

        # 🌟 Boost sensitivity (18.0x multiplier maps speech volume to a solid 0.5 - 1.0 opening)
        instant_energy = min(1.0, rms * 18.0)

        # Fast attack (opens instantly on syllables), smooth release
        if instant_energy > self.target_energy:
            self.target_energy = instant_energy
        else:
            self.target_energy += (instant_energy - self.target_energy) * 0.30

    def _animation_tick(self):
        self.time += 0.035

        # Smooth speech decay towards target
        self.speech_energy += (self.target_energy - self.speech_energy) * 0.45
        # Passive decay so mouth closes naturally between words
        self.target_energy = max(0.0, self.target_energy - 0.05)

        # 🌟 EXAGGERATED DISPLACEMENT: 0.35 displacement creates an obvious, natural mouth opening
        mouth_open = self.speech_energy * 0.35
        jaw_drop = self.jaw_weights[:, None] * np.array(
            [0.0, -mouth_open, -mouth_open * 0.28], dtype=np.float32
        )

        self.deformed_vertices = self.base_vertices + jaw_drop
        self.update()

    def initializeGL(self):
        glEnable(GL_DEPTH_TEST)
        glDepthFunc(GL_LEQUAL)
        glEnable(GL_BLEND)
        glBlendFunc(GL_SRC_ALPHA, GL_ONE)
        #glEnable(GL_LINE_SMOOTH)
        #glHint(GL_LINE_SMOOTH_HINT, GL_NICEST)
        #glEnable(GL_POINT_SMOOTH)
        glClearColor(0.005, 0.008, 0.015, 1.0)

    def resizeGL(self, w: int, h: int):
        glViewport(0, 0, w, h)

    def paintGL(self):
        glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)

        w = self.width()
        h = self.height()
        aspect = max(1.0, w / max(1.0, h))

        glMatrixMode(GL_PROJECTION)
        glLoadIdentity()

        fov = 40.0
        z_near = 0.1
        z_far = 100.0
        f = 1.0 / math.tan(math.radians(fov) / 2.0)
        m = [
            f / aspect,
            0,
            0,
            0,
            0,
            f,
            0,
            0,
            0,
            0,
            (z_far + z_near) / (z_near - z_far),
            -1,
            0,
            0,
            (2.0 * z_far * z_near) / (z_near - z_far),
            0,
        ]
        glLoadMatrixf(m)

        glMatrixMode(GL_MODELVIEW)
        glLoadIdentity()
        glTranslatef(0.0, -0.05, -2.60)

        idle_sway_y = math.sin(self.time * 0.40) * 2.4
        idle_breathe = math.sin(self.time * 1.1) * 0.008

        glRotatef(self.rot_x, 1.0, 0.0, 0.0)
        glRotatef(self.rot_y + idle_sway_y, 0.0, 1.0, 0.0)
        glScalef(
            1.22 + idle_breathe, 1.22 + idle_breathe, 1.22 + idle_breathe
        )

        v = self.deformed_vertices
        e = self.edges

        # 1. Render glowing wireframe edges
        #glLineWidth(1.1)
        glBegin(GL_LINES)
        for idx1, idx2 in e:
            p1 = v[idx1]
            p2 = v[idx2]

            z_avg = (p1[2] + p2[2]) * 0.5
            depth_t = max(0.0, min(1.0, (z_avg + 0.45) / 0.95))

            r_c = 0.02 * (1.0 - depth_t)
            g_c = (0.35 + 0.65 * depth_t) * self.glow_intensity
            b_c = (0.70 + 0.30 * depth_t) * self.glow_intensity
            alpha = (0.25 + 0.65 * depth_t) * min(1.0, self.glow_intensity)

            glColor4f(r_c, g_c, b_c, alpha)
            glVertex3f(p1[0], p1[1], p1[2])
            glVertex3f(p2[0], p2[1], p2[2])
        glEnd()

        # 2. Render glowing synth eyes
        glPointSize(3.5)
        glBegin(GL_POINTS)
        for idx in np.where(self.eye_mask)[0]:
            pt = v[idx]
            glColor4f(0.85, 1.0, 1.0, 0.95)
            glVertex3f(pt[0], pt[1], pt[2])
        glEnd()

        # 3. Render constellation node points across face
        glPointSize(1.8)
        glBegin(GL_POINTS)
        for i in range(0, len(v), 3):
            if not self.eye_mask[i] and v[i][2] > -0.15:
                pt = v[i]
                p_depth = max(0.0, min(1.0, (pt[2] + 0.15) / 0.75))
                glColor4f(
                    0.15 * p_depth,
                    0.85 * self.glow_intensity,
                    1.0 * self.glow_intensity,
                    0.40 * p_depth,
                )
                glVertex3f(pt[0], pt[1], pt[2])
        glEnd()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.last_mouse_pos = event.pos()

    def mouseMoveEvent(self, event):
        if self.last_mouse_pos is not None:
            dx = event.pos().x() - self.last_mouse_pos.x()
            dy = event.pos().y() - self.last_mouse_pos.y()
            self.rot_y += dx * 0.5
            self.rot_x += dy * 0.5
            self.rot_x = max(-75.0, min(75.0, self.rot_x))
            self.last_mouse_pos = event.pos()
            self.update()

    def mouseReleaseEvent(self, event):
        self.last_mouse_pos = None

    def mouseDoubleClickEvent(self, event):
        self.rot_x = 2.0
        self.rot_y = 0.0
        self.update()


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

        self.available_traits: list[str] = list(available_traits)
        self.json_data = None
        self.personality_data: dict[str, int] = {}
        self.load_data()

        # Fixed Window Metrics
        self.setFixedSize(1385, 946)
        self.setWindowTitle("INFERENCE ENGINE PARAMETER INTERFACE PLATFORM")
        self.setStyleSheet(DARK_STYLESHEET)
        self.motion_jpeg_buffer: list[bytes] = []

        self.dropped_files = []
        self.camera_list: list[tuple[str, int]] = get_webcams()
        self.active_stream = None
        self.stream_active_index = -1
        self.stream_paused = False

        self.slider_labels: dict[str, QLabel] = {}
        self.slider_widgets: dict[str, QSlider] = {}

        self.init_ui()

        # Connect Thread-safe Signals
        self.sig_update_text.connect(self._on_text_received)
        self.sig_camera_frame.connect(self.webcam_viewport.set_frame)
        # 🌟 AUDIO LIP-SYNC: Real-time speech stream drives 3D Avatar mouth
        self.sig_audio_chunk.connect(self.avatar_3d.push_audio_chunk)

    def load_data(self):
        if not os.path.exists(self.json_path):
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

            self.personality_data = {}
            for trait in self.available_traits:
                raw_val = raw_traits.get(trait, 50)
                try:
                    self.personality_data[trait] = int(float(raw_val))
                except (ValueError, TypeError):
                    self.personality_data[trait] = 50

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
        # 1. UPPER DECK: [ Left: Dialogue & EQ ] | [ Right: 3D Hologram Avatar ]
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

        self._build_trait_sliders()

        sliders_scroll.setWidget(self.sliders_container)
        p_layout.addWidget(sliders_scroll)
        left_col.addWidget(persona_frame)

        top_section.addLayout(left_col, 1)

        # 1C. DELORES 3D Holographic Wireframe Neural Avatar (Right, 468px tall)
        vis_frame = QFrame()
        vis_frame.setProperty("class", "panel")
        vis_frame.setFixedHeight(468)
        vis_layout = QVBoxLayout(vis_frame)
        vis_layout.setContentsMargins(10, 8, 10, 10)

        vis_title = QLabel(
            "DELORES // 3D HOLOGRAPHIC NEURAL AVATAR [LIP-SYNC ACTIVE]"
        )
        vis_title.setProperty("class", "panel-title")
        vis_layout.addWidget(vis_title)

        # 🌟 DELORES AVATAR VIEWPORT (Loads /python/delores.obj automatically)
        self.avatar_3d = GLWireframeAvatarWidget()
        vis_layout.addWidget(self.avatar_3d)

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
        self.cam_combo.currentIndexChanged.connect(
            self._on_cam_selection_changed
        )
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

    def update_text(self, name: str, text: str):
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
                            if mime_type and "image" in mime_type:
                                input_image = Image.open(_path)
                                input_image.thumbnail(
                                    (512, 512), Image.Resampling.LANCZOS
                                )
                                image_type = (
                                    input_image.format
                                    if input_image.format
                                    else "JPEG"
                                )

                                buffer = BytesIO()
                                input_image.save(buffer, format=image_type)
                                image_bytes = buffer.getvalue()
                                print(
                                    "Propagating image payload format:"
                                    f" {image_type.lower()}"
                                )
                                model_output = proxy.image_inference(
                                    prompt=(
                                        "Describe the photo you see in detail."
                                    ),
                                    image_bytes=image_bytes,
                                )
                                description = model_output["choices"][0][
                                    "message"
                                ]["content"]
                                add_vision_entry(
                                    model_output["choices"][0]["message"]
                                )
                                self.update_text(args.voice, description)

                            elif mime_type and "pdf" in mime_type:
                                pdf_text = extract_pdf_text(_path)

                                payload = [
                                    {
                                        "role": "developer",
                                        "content": (
                                            "The user has loaded reference"
                                            f" document: {os.path.basename(_path)}\n\nDOCUMENT"
                                            f" CONTENTS:\n{pdf_text}"
                                        ),
                                    },
                                    {
                                        "role": "user",
                                        "content": (
                                            "Read and analyze this document."
                                        ),
                                    },
                                ]

                                add_chat_entry(
                                    "reference_document",
                                    {
                                        "file_path": os.path.basename(_path),
                                        "content": (
                                            f" CONTENTS:\n{pdf_text}"
                                        ),
                                    },
                                )
                                model_output = (
                                    proxy.inference_and_get_response_object(
                                        payload, 250
                                    )
                                )
                                response = model_output["choices"][0]["message"]
                                description = response["content"]
                                self.update_text(args.voice, description)
                                add_chat_entry(args.voice, response)

                    threading.Thread(
                        target=obj_inference, args=(norm,), daemon=True
                    ).start()

        self._refresh_doc_list()

    def _refresh_doc_list(self):
        for i in reversed(range(self.docs_container_layout.count())):
            item = self.docs_container_layout.itemAt(i)
            widget = item.widget() if item else None
            if widget and widget != self.empty_msg:
                self.docs_container_layout.removeWidget(widget)
                widget.deleteLater()

        if not self.dropped_files:
            self.empty_msg.setVisible(True)
        else:
            self.empty_msg.setVisible(False)
            for filepath in self.dropped_files:
                row = QFrame()
                row.setStyleSheet(
                    "background-color: #080808; border: 1px solid #1a1a1a;"
                    " padding: 4px;"
                )
                row_layout = QHBoxLayout(row)
                row_layout.setContentsMargins(8, 2, 8, 2)

                fname = os.path.basename(filepath)
                lbl = QLabel(f">> {fname.upper()}")
                lbl.setStyleSheet("color: #cccccc; font-size: 11px;")
                row_layout.addWidget(lbl)
                row_layout.addStretch()

                del_btn = QPushButton("X")
                del_btn.setFixedSize(22, 22)
                del_btn.setStyleSheet(
                    "background-color: #260c0c; color: #ff5555; border: 1px"
                    " solid #441111;"
                )
                del_btn.clicked.connect(
                    lambda _, fp=filepath: self._remove_doc(fp)
                )
                row_layout.addWidget(del_btn)

                self.docs_container_layout.addWidget(row)

    def _remove_doc(self, filepath: str):
        if filepath in self.dropped_files:
            self.dropped_files.remove(filepath)
            self._refresh_doc_list()

    def build_mjpeg(self, frame: bytes, duration: float = 5.0) -> bytes | None:
        """Accumulates frames over real-world elapsed time (seconds).

        Guaranteed to fire every `duration` seconds regardless of actual
        webcam FPS.
        """
        now = time.time()

        if (
            not hasattr(self, "_mjpeg_batch_start")
            or self._mjpeg_batch_start is None
        ):
            self._mjpeg_batch_start = now

        self.motion_jpeg_buffer.append(frame)

        elapsed = now - self._mjpeg_batch_start
        if elapsed < duration:
            return None

        mjpeg_data = b"".join(self.motion_jpeg_buffer)
        self.motion_jpeg_buffer.clear()
        self._mjpeg_batch_start = now

        return mjpeg_data

    def periodic_task(self, stop_event, interval_seconds, frame_bytes):
        while not stop_event.is_set():
            print(f"Task executed at {time.strftime('%X')}")
            with Pyro5.api.Proxy(self.pyro_host) as proxy:
                print("image inferencing", self.pyro_host)
                model_output = proxy.image_inference(
                    prompt="Describe the photo you see in detail.",
                    motion_jpeg=frame_bytes,
                    max_frames=30,
                )
                print(model_output)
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
                        mjpeg = self.build_mjpeg(frame=frame_bytes, duration=5.0)
                        if mjpeg is not None:

                            def mjpeg_inference(mjpeg):
                                with Pyro5.api.Proxy(self.pyro_host) as proxy:
                                    print(
                                        f"video inferencing [mjpeg size:"
                                        f" {len(mjpeg)} bytes] ->"
                                        f" {self.pyro_host}"
                                    )
                                    model_output = proxy.video_inference(
                                        """Andy, Joziah (pronounced joh-ZY-uh), and Rhiannon (pronounced ree-AN-uhn) are the members of the household.\n
Andy and Rhiannon are Joziah's parents. Joziah is 5 years old.\n
Describe who you see, and what they are doing in detail.\n
If you see someone you know, say hello to them. Address them by their name.\n
If you see someone who is known, say hello to them. Introduce yourself and ask them for their name.\n""",
                                        mjpeg,
                                        30,
                                    )
                                    add_vision_entry(
                                        model_output["choices"][0]["message"]
                                    )
                                    self.update_text(
                                        args.voice,
                                        model_output["choices"][0]["message"][
                                            "content"
                                        ],
                                    )

                            threading.Thread(
                                target=mjpeg_inference,
                                args=(mjpeg,),
                                daemon=True,
                            ).start()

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
            self.w_status_lbl.setText(
                f"LIVE WEBCAM FEED // DEV {dev_idx}: ACTIVE"
            )
            t = threading.Thread(
                target=self._camera_stream_worker, args=(dev_idx,), daemon=True
            )
            self.active_stream = t
            t.start()

    def _toggle_pause(self):
        self.stream_paused = not self.stream_paused
        self.webcam_viewport.set_paused(self.stream_paused)
        self.pause_btn.setText("RESUME" if self.stream_paused else "PAUSE")

    def play_audio(self, audio_arr: np.ndarray, sample_rate: int):
        def _playback_pipeline():
            try:
                data_float = (
                    audio_arr.astype(np.float32)
                    if audio_arr.dtype != np.float32
                    else audio_arr
                )
                block_size = 256
                total_frames = len(data_float)
                
                with sd.OutputStream(
                    samplerate=sample_rate,
                    channels=1,
                    blocksize=block_size,
                    dtype="float32",
                ) as stream_out:
                    for start_idx in range(0, total_frames, block_size):
                        end_idx = min(start_idx + block_size, total_frames)
                        chunk = data_float[start_idx:end_idx]
                        if len(chunk) == 0:
                            break
                        if len(chunk) < block_size:
                            padded = np.zeros(block_size, dtype=np.float32)
                            padded[: len(chunk)] = chunk
                            chunk = padded

                        stream_out.write(chunk)
                        # 🌟 Emits chunk in hardware-sync to speaker output
                        self.sig_audio_chunk.emit(chunk)

                # Reset mouth to closed position when speech chunk finishes
                self.sig_audio_chunk.emit(
                    np.zeros(block_size, dtype=np.float32)
                )
            except Exception as ex:
                print(f"[Audio Error]: {ex}", file=sys.stderr)

        try:
            play = threading.Thread(target=_playback_pipeline, daemon=True)
            play.start()
            play.join()
        except RuntimeError as e:
            print(e)
            

    def play_audio_tensor(self, audio_tensor: torch.Tensor, sample_rate: int):
        try:
            arr = audio_tensor.detach().cpu().numpy().flatten()
            self.play_audio(arr, sample_rate)
        except Exception as ex:
            print(f"[Audio Tensor Error]: {ex}", file=sys.stderr)

    def closeEvent(self, event: QCloseEvent) -> None:
        """Cleanly terminates all camera workers, audio streams, OpenGL avatar loops,

        and guarantees all background threads exit without hanging.
        """
        print("[SHUTDOWN] Window close triggered. Terminating all threads...")

        self.stream_active_index = -1
        self.stream_paused = True

        # Stop 3D Avatar OpenGL timer
        if hasattr(self, "avatar_3d") and hasattr(self.avatar_3d, "timer"):
            self.avatar_3d.timer.stop()

        if hasattr(self, "transcriber") and hasattr(self.transcriber, "stop"):
            try:
                self.transcriber.stop()
            except Exception:
                pass

        event.accept()
        os._exit(0)

    def process_text(self, user_input: str):
        global chat_enabled, do_inference, messagingInProgress
        user_input = user_input.lower().strip()
        print_blue("user_input = user_input.lower().strip()")
        while messagingInProgress:
            time.sleep(1)
        messagingInProgress = True
        
        try:
            if len(user_input.strip()) > 0:
                if remove_punctuations(user_input).lower().strip() == "exit":
                    os._exit(0)

                if remove_punctuations(user_input) == "clear chat history":
                    chat.clear()
                    vision.clear()
                    rm(chat_history_file)
                    #speak("Confirmed... the chat history has been cleared",args.voice, 0.035,)
                    return

                if not filter_system.should_discard_stt(user_input):
                    _payload_ = get_named_instructions_for(
                        args.voice, args.instruction_path
                    )
                    if do_inference and Path(chat_history_file).is_file():
                        with open(
                            chat_history_file, "r", encoding="utf-8"
                        ) as file:
                            chat.clear()
                            chat.extend(json.load(file))

                    _payload_.append({
                        "role": "developer",
                        "content": json.dumps({
                            "current_time": (
                                get_llm_readable_timestamp_cleaned()
                            )
                        }),
                    })

                    system_memory: dict = {
                        "chat_history": chat,
                        "vision_history": vision,
                    }
                    _payload_.append({
                        "role": "developer",
                        "content": json.dumps({"system_memory": system_memory}),
                    })

                    self.update_text("user", user_input)
                    user_input_json = user_message(user_input)
                    _payload_.append(user_input_json)
                    if do_inference:
                        user_input_json = add_chat_entry(
                            "user", user_input_json
                        )

                    if do_inference:
                        _i = time.time()
                        with Pyro5.api.Proxy(self.pyro_host) as proxy:
                            (
                                audio_data,
                                sample_rate,
                                response,
                            ) = (
                                proxy.inference_and_get_response_and_voice_objects(
                                    messages=_payload_,
                                    voice=args.voice,
                                    max_new_tokens=args.max_output_tokens,
                                    temperature=args.temperature,
                                )
                            )

                            printTotalRuntime(
                                _i,
                                "inference_and_get_response_and_voice_objects",
                            )

                            response = response["choices"][0]["message"]
                            model_text_response = str(
                                response["content"]
                            ).strip().lower()
                            if "-ignored-" in model_text_response.lower():
                                add_chat_entry(
                                    "background_noise", user_input_json
                                )
                                return
                            else:
                                add_chat_entry(args.voice, response)
                                self.update_text(
                                    args.voice, model_text_response
                                )
                                filter_system.register_tts_output(
                                    model_text_response
                                )
                                self.play_audio_tensor(
                                    (
                                        audio_data
                                        if isinstance(
                                            audio_data, torch.Tensor
                                        )
                                        else torch.tensor(audio_data)
                                    ),
                                    sample_rate,
                                )

                        if len(chat) > 0:
                            mkdir(Path(chat_history_file).parent)
                            print(
                                json.dumps(chat, indent=4),
                                file=open(chat_history_file, "w"),
                            )

                else:
                    print(in_red(f"[system echo <<{user_input}>> is ignored]."))
        except Exception as e:
            raise e
        finally:
            
            messagingInProgress = False

    def process_audio(self, user_input: str, _audio_data: AudioData):
        global chat_enabled, do_inference, messagingInProgress
        while messagingInProgress:
            time.sleep(1)
        messagingInProgress = True
        
        try:
            if do_inference:
                _payload_ = get_named_instructions_for(
                    args.voice, args.instruction_path
                )
                _payload_.append({
                    "role": "developer",
                    "content": json.dumps({
                        "current_time": (
                            get_llm_readable_timestamp_cleaned()
                        )
                    }),
                })
                if do_inference and Path(chat_history_file).is_file():
                    with open(
                        chat_history_file, "r", encoding="utf-8"
                    ) as file:
                        chat.clear()
                        chat.extend(json.load(file))

                    system_memory: dict = {
                        "chat_history": chat,
                        "vision_history": vision,
                    }
                    _payload_.append({
                        "role": "developer",
                        "content": json.dumps({"system_memory": system_memory}),
                    })

                self.update_text("user", user_input.strip().lower())
                user_input_json = user_message(user_input)
                user_input_json = add_chat_entry("user", user_input_json)

                with Pyro5.api.Proxy(self.pyro_host) as proxy:
                    audio_data, sample_rate, response = (
                        proxy.audio_inference_voice(
                            args.voice,
                            _payload_,
                            "",
                            _audio_data.bytes,
                            _audio_data.sample_rate,
                            _audio_data.dtype,
                            _audio_data.shape,
                            True,
                        )
                    )
                    response_text = str(
                        response["choices"][0]["message"]["content"]
                    ).strip().lower()
                    add_chat_entry(
                        args.voice, response["choices"][0]["message"]
                    )
                    self.update_text(args.voice, response_text)
                    self.play_audio_tensor(
                        (
                            audio_data
                            if isinstance(audio_data, torch.Tensor)
                            else torch.tensor(audio_data)
                        ),
                        sample_rate,
                    )

        except Exception as e:
            raise e
        finally:
            
            messagingInProgress = False

    def process(self, user_input: str, audio_data: AudioData) -> None:

        if args.no_inference: pass
            
            #speak(user_input, args.voice, 0.035, )
            
        else:
            
            try:
                if args.audio_input:
                    self.process_audio(user_input, audio_data)
                else:
                    self.process_text(user_input)
            except Exception as e:
                raise e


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

    transcriber = SentenceIsolatedTranscriber(
        model_name="tiny.en", endpoint=_app
    )
    _app.transcriber = transcriber
    

    transcriber_thread = threading.Thread(target=transcriber.start, daemon=True)
    transcriber_thread.start()

    sys.exit(qt_app.exec())
