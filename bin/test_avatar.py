#!/usr/bin/env python3
"""DELORES 3D HOLOGRAPHIC WIREFRAME AVATAR PROTOTYPE

Interactive testbed for real-time speech-reactive 3D wireframe head.
- Additive neon glow (GL_SRC_ALPHA, GL_ONE)
- Real-time procedural jaw & lip articulation
- Interactive 3D mouse orbit & idle micro-sway
"""

import math
import sys
import numpy as np

# Universal Qt6 Import (PyQt6 / PySide6)
try:
    from PyQt6.QtCore import Qt, QTimer, pyqtSignal as Signal
    from PyQt6.QtGui import QColor, QFont
    from PyQt6.QtOpenGLWidgets import QOpenGLWidget
    from PyQt6.QtWidgets import (
        QApplication,
        QCheckBox,
        QFrame,  # <--- ADD THIS
        QHBoxLayout,
        QLabel,
        QMainWindow,
        QPushButton,
        QSlider,
        QVBoxLayout,
        QWidget,
    )
except ImportError:
    from PySide6.QtCore import Qt, QTimer, Signal
    from PySide6.QtGui import QColor, QFont
    from PySide6.QtOpenGLWidgets import QOpenGLWidget
    from PySide6.QtWidgets import (
        QApplication,
        QCheckBox,
        QFrame,  # <--- AND HERE
        QHBoxLayout,
        QLabel,
        QMainWindow,
        QPushButton,
        QSlider,
        QVBoxLayout,
        QWidget,
    )

from OpenGL.GL import *


# -----------------------------------------------------------------------------
# Procedural 3D Anatomical Head Mesh Generator
# -----------------------------------------------------------------------------
def generate_procedural_head(
    rings: int = 34, sectors: int = 42
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Generates an anatomical 3D wireframe head mesh with:

    - Recessed eye sockets
    - Defined nasal bridge & projected tip
    - Articulating upper/lower lips & jaw
    - Cranial taper and cervical base
    Returns: (base_vertices, edge_indices, jaw_weights)
    """
    vertices = []
    jaw_weights = []

    for r in range(rings):
        v = r / (rings - 1)  # 0.0 (top of skull) to 1.0 (neck)
        y = 1.0 - 2.1 * v  # Y spans from +1.0 down to -1.1

        # Base cranial radius profiling
        if y > 0.3:
            # Upper cranium / skull dome
            rad = math.sqrt(max(0.01, 1.0 - ((y - 0.3) / 0.75) ** 2)) * 0.78
            z_bias = 0.0
        elif y > -0.5:
            # Mid-face to jawline taper
            rad = 0.74 - (0.3 - y) * 0.18
            z_bias = 0.08
        else:
            # Lower jaw tapering into neck
            rad = 0.58 - (-0.5 - y) * 0.45
            z_bias = -0.05

        for s in range(sectors):
            u = s / sectors
            angle = u * 2.0 * math.pi

            # Base elliptical profile
            x = math.sin(angle) * rad * 0.90
            z = (math.cos(angle) * rad * 1.05) + z_bias

            # --- ANATOMICAL FACE DEFORMATION (Front half: z > 0) ---
            jaw_weight = 0.0

            if z > 0.0:
                nx = x / max(0.01, rad)
                front_fac = max(0.0, math.cos(angle))

                # 1. Eye Sockets: Recessed depressions at y in [0.12, 0.32], |x| ~ 0.28
                eye_dist = math.sqrt(
                    (abs(x) - 0.28) ** 2 + ((y - 0.22) * 1.6) ** 2
                )
                if eye_dist < 0.22:
                    indent = math.cos(eye_dist / 0.22 * (math.pi / 2)) * 0.16
                    z -= indent

                # 2. Nose Bridge & Tip: Projecting ridge down the center
                if -0.08 < y < 0.28 and abs(x) < 0.14:
                    nose_h = (1.0 - abs(x) / 0.14) * 0.22
                    nose_p = math.sin((y + 0.08) / 0.36 * math.pi) * nose_h
                    z += nose_p

                # 3. Mouth & Lips
                # Upper Lip
                if -0.15 < y < -0.08 and abs(x) < 0.20:
                    lip_p = (
                        (1.0 - abs(x) / 0.20)
                        * math.sin((y + 0.15) / 0.07 * math.pi)
                        * 0.08
                    )
                    z += lip_p

                # Lower Lip
                if -0.26 < y < -0.16 and abs(x) < 0.18:
                    lip_p = (
                        (1.0 - abs(x) / 0.18)
                        * math.sin((y + 0.26) / 0.10 * math.pi)
                        * 0.07
                    )
                    z += lip_p
                    jaw_weight = (1.0 - abs(x) / 0.18) * 0.85

                # 4. Chin & Lower Jaw
                if -0.58 < y < -0.32 and abs(x) < 0.20:
                    chin_p = (
                        (1.0 - abs(x) / 0.20)
                        * math.sin((y + 0.58) / 0.26 * math.pi)
                        * 0.14
                    )
                    z += chin_p
                    jaw_weight = 1.0

                # Broader jaw weight gradient for smooth speech articulation
                if y < -0.16 and front_fac > 0.3:
                    jaw_weight = max(
                        jaw_weight, min(1.0, (-0.16 - y) * 2.2 * front_fac)
                    )

            vertices.append([x, y, z])
            jaw_weights.append(jaw_weight)

    vertices = np.array(vertices, dtype=np.float32)
    jaw_weights = np.array(jaw_weights, dtype=np.float32)

    # Compile wireframe grid edges (horizontal rings + vertical longitudinal lines)
    edges = []
    for r in range(rings):
        for s in range(sectors):
            cur = r * sectors + s
            # Connect horizontal ring neighbor
            next_s = r * sectors + ((s + 1) % sectors)
            edges.append([cur, next_s])

            # Connect vertical longitudinal neighbor
            if r < rings - 1:
                next_r = (r + 1) * sectors + s
                edges.append([cur, next_r])

    edges = np.array(edges, dtype=np.uint32)
    return vertices, edges, jaw_weights


# -----------------------------------------------------------------------------
# 3D Hologram Avatar OpenGL Widget
# -----------------------------------------------------------------------------
class GLWireframeAvatarWidget(QOpenGLWidget):

    def __init__(self, parent=None):
        super().__init__(parent)
        self.base_vertices, self.edges, self.jaw_weights = (
            generate_procedural_head()
        )
        self.deformed_vertices = self.base_vertices.copy()

        # Articulation & Audio-reactive parameters
        self.speech_energy = 0.0  # Normalized speech amplitude [0.0 - 1.0]
        self.target_energy = 0.0
        self.glow_intensity = 1.25

        # 3D Orbit & Mouse Tracking
        self.rot_x = 8.0
        self.rot_y = 0.0
        self.last_mouse_pos = None

        # Animation timing
        self.time = 0.0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._animation_tick)
        self.timer.start(16)  # ~60 FPS

    def set_speech_energy(self, energy: float):
        """Feed normalized audio RMS or FFT amplitude [0.0 to 1.0] directly."""
        self.target_energy = max(0.0, min(1.0, float(energy)))

    def _animation_tick(self):
        self.time += 0.035

        # Smooth attack & decay on speech energy
        self.speech_energy += (self.target_energy - self.speech_energy) * 0.35

        # Jaw articulation: displace vertices downward and slightly inward
        mouth_open = self.speech_energy * 0.28
        jaw_drop = self.jaw_weights[:, None] * np.array(
            [0.0, -mouth_open, -mouth_open * 0.3], dtype=np.float32
        )

        self.deformed_vertices = self.base_vertices + jaw_drop
        self.update()

    def initializeGL(self):
        glEnable(GL_DEPTH_TEST)
        glDepthFunc(GL_LEQUAL)

        # Luminous Additive Hologram Blending (multiplies overlapping lines into neon)
        glEnable(GL_BLEND)
        glBlendFunc(GL_SRC_ALPHA, GL_ONE)

        glEnable(GL_LINE_SMOOTH)
        glHint(GL_LINE_SMOOTH_HINT, GL_NICEST)
        glEnable(GL_POINT_SMOOTH)

        glClearColor(0.005, 0.008, 0.015, 1.0)  # Pure deep obsidian

    def resizeGL(self, w: int, h: int):
        glViewport(0, 0, w, h)

    def paintGL(self):
        glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)

        w = self.width()
        h = self.height()
        aspect = max(1.0, w / max(1.0, h))

        # Setup Perspective Projection Matrix
        glMatrixMode(GL_PROJECTION)
        glLoadIdentity()

        # Perspective view (FOV 45 deg)
        fov = 42.0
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
        glTranslatef(0.0, 0.05, -3.2)

        # Subtle idle life-like breathing and micro-rotation
        idle_sway_y = math.sin(self.time * 0.45) * 2.8
        idle_breathe = math.sin(self.time * 1.2) * 0.012

        # Apply rotation (User mouse orbit + idle sway)
        glRotatef(self.rot_x, 1.0, 0.0, 0.0)
        glRotatef(self.rot_y + idle_sway_y, 0.0, 1.0, 0.0)
        glScalef(1.0 + idle_breathe, 1.0 + idle_breathe, 1.0 + idle_breathe)

        v = self.deformed_vertices
        e = self.edges

        # -------------------------------------------------------------
        # 1. RENDER 3D GLOWING WIREFRAME LINES
        # -------------------------------------------------------------
        glLineWidth(1.2)
        glBegin(GL_LINES)
        for idx1, idx2 in e:
            p1 = v[idx1]
            p2 = v[idx2]

            # Depth-gradient coloring (Facial front = Electric Cyan, Back = Deep Navy)
            z_avg = (p1[2] + p2[2]) * 0.5
            depth_t = max(0.0, min(1.0, (z_avg + 0.6) / 1.3))

            # Color interpolation: Deep Blue -> Electric Hologram Cyan
            r_c = 0.02 * (1.0 - depth_t)
            g_c = (0.25 + 0.70 * depth_t) * self.glow_intensity
            b_c = (0.60 + 0.40 * depth_t) * self.glow_intensity
            alpha = (0.20 + 0.65 * depth_t) * min(1.0, self.glow_intensity)

            glColor4f(r_c, g_c, b_c, alpha)
            glVertex3f(p1[0], p1[1], p1[2])
            glVertex3f(p2[0], p2[1], p2[2])
        glEnd()

        # -------------------------------------------------------------
        # 2. RENDER GLOWING VERTEX NODES (Constellation Dots)
        # -------------------------------------------------------------
        glPointSize(2.4)
        glBegin(GL_POINTS)
        for i in range(len(v)):
            pt = v[i]
            if pt[2] > -0.2:  # Draw points primarily on the visible face
                p_depth = max(0.0, min(1.0, (pt[2] + 0.2) / 0.9))
                glColor4f(
                    0.2 * p_depth,
                    0.95 * self.glow_intensity,
                    1.0 * self.glow_intensity,
                    0.55 * p_depth,
                )
                glVertex3f(pt[0], pt[1], pt[2])
        glEnd()

    # --- Mouse Drag Interaction for 3D Orbiting ---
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


# -----------------------------------------------------------------------------
# Standalone Prototype Window & Controls
# -----------------------------------------------------------------------------
class AvatarPrototypeWindow(QMainWindow):

    def __init__(self):
        super().__init__()
        self.setWindowTitle("DELORES // 3D WIREFRAME AVATAR TESTBED")
        self.resize(1000, 780)
        self.setStyleSheet("""
            QWidget { background-color: #030508; color: #d0e5ff; font-family: monospace; font-size: 12px; }
            QFrame.panel { background-color: #050a12; border: 1px solid #102538; }
            QPushButton { background-color: #0c1c2e; border: 1px solid #00aaff; color: #00d5ff; padding: 6px 14px; font-weight: bold; }
            QPushButton:hover { background-color: #00aaff; color: #000; }
            QSlider::groove:horizontal { height: 4px; background: #0c1c2e; }
            QSlider::handle:horizontal { background: #00d5ff; width: 14px; margin: -5px 0; border-radius: 2px; }
        """)

        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        # 1. 3D Viewport
        self.avatar = GLWireframeAvatarWidget()
        layout.addWidget(self.avatar, 1)

        # 2. Control Deck
        ctrl_frame = QFrame()
        ctrl_frame.setProperty("class", "panel")
        c_layout = QHBoxLayout(ctrl_frame)
        c_layout.setContentsMargins(14, 10, 14, 10)
        c_layout.setSpacing(18)

        # Speech Simulation Button
        self.speak_btn = QPushButton("SIMULATE SPEECH [HOLD / PULSE]")
        self.speak_btn.pressed.connect(self._start_speech)
        self.speak_btn.released.connect(self._stop_speech)
        c_layout.addWidget(self.speak_btn)

        # Automatic Audio-Wave Chatter Generator
        self.auto_talk_chk = QCheckBox("AUTO CHATTER STREAM")
        self.auto_talk_chk.stateChanged.connect(self._toggle_auto_chatter)
        c_layout.addWidget(self.auto_talk_chk)

        # Hologram Glow Intensity Slider
        c_layout.addWidget(QLabel("GLOW:"))
        self.glow_slider = QSlider(Qt.Orientation.Horizontal)
        self.glow_slider.setRange(50, 200)
        self.glow_slider.setValue(125)
        self.glow_slider.valueChanged.connect(self._on_glow_changed)
        c_layout.addWidget(self.glow_slider)

        # Reset Orbit Button
        reset_btn = QPushButton("RESET VIEW")
        reset_btn.clicked.connect(self._reset_view)
        c_layout.addWidget(reset_btn)

        layout.addWidget(ctrl_frame)

        # Background audio oscillation timer for auto-chatter testing
        self.speech_sim_timer = QTimer(self)
        self.speech_sim_timer.timeout.connect(self._simulate_speech_audio)
        self.sim_t = 0.0

    def _start_speech(self):
        self.avatar.set_speech_energy(0.85)

    def _stop_speech(self):
        self.avatar.set_speech_energy(0.0)

    def _toggle_auto_chatter(self, state):
        if state:
            self.speech_sim_timer.start(35)
        else:
            self.speech_sim_timer.stop()
            self.avatar.set_speech_energy(0.0)

    def _simulate_speech_audio(self):
        self.sim_t += 0.25
        # Multi-frequency simulated voice modulation (syllables, consonants, pauses)
        energy = (
            math.sin(self.sim_t * 1.5) * 0.40
            + math.sin(self.sim_t * 4.2) * 0.35
            + math.sin(self.sim_t * 8.7) * 0.25
        )
        # Random syllable rhythm
        envelope = max(0.0, math.sin(self.sim_t * 0.35))
        self.avatar.set_speech_energy(max(0.0, energy) * envelope * 1.2)

    def _on_glow_changed(self, val):
        self.avatar.glow_intensity = val / 100.0

    def _reset_view(self):
        self.avatar.rot_x = 8.0
        self.avatar.rot_y = 0.0
        self.avatar.update()


# -----------------------------------------------------------------------------
# Main Entry Point
# -----------------------------------------------------------------------------
if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = AvatarPrototypeWindow()
    window.show()
    sys.exit(app.exec())
