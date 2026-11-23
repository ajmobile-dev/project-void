#!/usr/bin/env python

import sys
import threading
import time
import numpy as np
from OpenGL.GL import *
from PyQt6.QtCore import pyqtSignal, QObject, QTimer
from PyQt6.QtOpenGLWidgets import QOpenGLWidget
from PyQt6.QtWidgets import QApplication, QMainWindow


class AudioBridge(QObject):
    """Thread-safe bridge to pass numpy data from any thread to the Qt GUI."""

    data_received = pyqtSignal(np.ndarray)


class WaveformVisualizer(QOpenGLWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.audio_data = np.zeros(512, dtype=np.float32)
        self.phase = 0.0

        # Use a timer to keep the OpenGL context rendering smooth animations (60 FPS)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update_animation)
        self.timer.start(16)

    def update_animation(self):
        self.phase += 0.05  # Slowly advance phase for idle/ambient movement
        self.update()  # Schedules a paintGL redraw

    def set_audio_data(self, data: np.ndarray):
        """Thread-safe asset updates handled via signal connection."""
        # Normalize incoming data dynamically between [-1.0, 1.0]
        max_val = np.max(np.abs(data))
        if max_val > 0:
            self.audio_data = data.astype(np.float32) / max_val
        else:
            self.audio_data = np.zeros(512, dtype=np.float32)

    def initializeGL(self):
        """Set up standard OpenGL states."""
        glClearColor(0.05, 0.05, 0.07, 1.0)  # Dark sleek background
        glEnable(GL_BLEND)
        glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)
        glEnable(GL_LINE_SMOOTH)
        glLineWidth(2.0)

    def resizeGL(self, w, h):
        glViewport(0, 0, w, h)
        glMatrixMode(GL_PROJECTION)
        glLoadIdentity()
        glOrtho(-1.0, 1.0, -1.0, 1.0, -1.0, 1.0)
        glMatrixMode(GL_MODELVIEW)

    def paintGL(self):
        glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)
        glLoadIdentity()

        if len(self.audio_data) == 0:
            return

        # Sample resolution matching our array data size
        steps = len(self.audio_data)
        x_coords = np.linspace(-1.0, 1.0, steps)

        # Layer 1: Cyan Foreground Layer (Primary Amplitude)
        glColor4f(0.0, 0.9, 1.0, 0.8)
        glBegin(GL_LINE_STRIP)
        for i in range(steps):
            y = self.audio_data[i] * 0.7
            glVertex2f(x_coords[i], y)
        glEnd()

        # Layer 2: Magenta Background Layer (Phase-shifted, smoothed harmonic)
        glColor4f(1.0, 0.0, 0.6, 0.4)
        glBegin(GL_LINE_STRIP)
        for i in range(steps):
            # Creates an abstract complex layer using a rolling sin wave modifier
            harmonic = np.sin(i * 0.05 + self.phase) * 0.1
            y = (self.audio_data[i] * 0.5) + harmonic
            glVertex2f(x_coords[i], y)
        glEnd()

        # Layer 3: Neon Green Center Core Glow
        glLineWidth(1.0)
        glColor4f(0.2, 1.0, 0.4, 0.3)
        glBegin(GL_QUAD_STRIP)
        for i in range(steps):
            y = self.audio_data[i] * 0.4
            glVertex2f(x_coords[i], y)
            glVertex2f(x_coords[i], -y * 0.2)
        glEnd()
        glLineWidth(2.0)


class MainWindow(QMainWindow):
    def __init__(self, bridge: AudioBridge):
        super().__init__()
        self.setWindowTitle("Complex Multi-Layer Waveform Visualizer")
        self.resize(800, 400)

        self.gl_widget = WaveformVisualizer(self)
        self.setCentralWidget(self.gl_widget)

        # Connect the thread bridge signal to the OpenGL visualizer setter
        self.bridge = bridge
        self.bridge.data_received.connect(self.gl_widget.set_audio_data)


class WaveformEngine:
    """Main interface class.
    Spawns the OpenGL UI context loop inside a separate background thread.
    """

    def __init__(self):
        self.bridge = AudioBridge()
        self.ui_thread = threading.Thread(target=self._run_ui, daemon=True)
        self.ui_thread.start()

    def _run_ui(self):
        # Initializing the QApplication instance strictly within the target thread context
        app = QApplication(sys.argv)
        self.window = MainWindow(self.bridge)
        self.window.show()
        sys.exit(app.exec())

    def play(self, data: np.ndarray):
        """Accepts a numpy array of audio data points and instantly pushes it to the UI thread."""
        if not isinstance(data, np.ndarray):
            raise TypeError("Input must be a numpy.ndarray")

        # Send data across thread boundaries safely via Qt Signals
        self.bridge.data_received.emit(data)


# ==========================================
# Example Usage Demonstration
# ==========================================
if __name__ == "__main__":

    engine = WaveformEngine()

    # Wait for the UI thread initialization window to frame up
    time.sleep(1.5)

    try:
        """
        for cycle in range(5):          
            t = np.linspace(0, 1, 512)
            synthetic_audio = (
                0.5 * np.sin(2 * np.pi * 5 * t)
                + 0.3 * np.sin(2 * np.pi * 12 * t)
                + 0.15 * np.random.randn(512)
            )
            engine.play(synthetic_audio)
            time.sleep(2.0)  # Hold sample state visible for 2 seconds before the next update
        # Keep application running to prove UI thread stays completely open and active
        """
        while True:
            time.sleep(1)

    except KeyboardInterrupt:
        print("\nExiting application...")
