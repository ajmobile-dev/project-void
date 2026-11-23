#!/python/.venv/bin/python
import os
import sys
import time
import threading
import numpy as np
from PyQt6.QtCore import Qt, QTimer, pyqtSignal as Signal
from PyQt6.QtGui import QSurfaceFormat, QKeySequence, QShortcut, QCloseEvent
from PyQt6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QFrame,
    QLabel,
    QVBoxLayout,
    QHBoxLayout,
)

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

try:
    from .dash_modules.theme import (
        DARK_STYLESHEET,
        EMOTION_PRESETS,
        available_traits,
        avaliable_traits,
    )
    from .dash_modules.console_log import ConsoleTranscriptModule
    from .dash_modules.avatar_viewport import WireframeAvatarWidget
    from .dash_modules.trait_sliders import TraitSlidersModule
    from .dash_modules.camera_viewport import WebcamWidget, CameraViewportModule
    from .dash_modules.docs_drop_pane import DropAreaWidget, extract_pdf_text
except ImportError:
    from dash_modules.theme import (
        DARK_STYLESHEET,
        EMOTION_PRESETS,
        available_traits,
        avaliable_traits,
    )
    from dash_modules.console_log import ConsoleTranscriptModule
    from dash_modules.avatar_viewport import WireframeAvatarWidget
    from dash_modules.trait_sliders import TraitSlidersModule
    from dash_modules.camera_viewport import WebcamWidget, CameraViewportModule
    from dash_modules.docs_drop_pane import DropAreaWidget, extract_pdf_text

try:
    from _face_utils_v2 import FaceIDService
except ImportError:
    FaceIDService = None

os.environ["QT_WAYLAND_DISABLE_WINDOWDECORATION"] = "1"

DEFAULT_OBJ = (
    "/root/Desktop/generated/Meshy_AI_Clay_Sculpture_Bust_3D_20261118_generate_obj/"
    "Meshy_AI_Clay_Sculpture_Bust_3D_20261118_generate.obj"
)
default_obj = DEFAULT_OBJ


def _ensure_qt_app() -> QApplication:
    """Ensures OpenGL 3.3 Core Profile and a QApplication singleton exist before any QWidget is constructed."""
    app = QApplication.instance()
    if app is None:
        fmt = QSurfaceFormat()
        fmt.setRenderableType(QSurfaceFormat.RenderableType.OpenGL)
        fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
        fmt.setVersion(3, 3)
        fmt.setDepthBufferSize(24)
        fmt.setSamples(4)
        fmt.setSwapInterval(1)
        QSurfaceFormat.setDefaultFormat(fmt)
        app = QApplication(sys.argv)
    return app


class DeloresModularDashboard(QMainWindow):
    sig_update_text = Signal(str)
    sig_camera_frame = Signal(bytes)
    sig_audio_chunk = Signal(np.ndarray)

    def __new__(cls, *args, **kwargs):
        cls._qt_app = _ensure_qt_app()
        return super().__new__(cls)

    def __init__(
        self,
        obj_path: str = DEFAULT_OBJ,
        json_path: str | dict | None = None,
        personality_profile: str | dict | None = None,
        chat_history: list | None = None,
        face_id_service=None,
        config_path: str | None = None,
    ):
        super().__init__()
        self.app = self._qt_app
        self.window_is_open = True
        self._pending_calls = []
        self.chat_history = chat_history if chat_history is not None else []

        # Instantiate FaceIDService automatically if available and not passed in
        if face_id_service is None and FaceIDService is not None:
            try:
                face_id_service = FaceIDService()
            except Exception as e:
                print(f"[DeloresModularDashboard] FaceIDService init warning: {e}", file=sys.stderr)
        self.id_service = face_id_service

        profile_target = json_path if json_path is not None else personality_profile

        # Exact Window Metrics & Obsidian Stylesheet from v4_delores_ui.py
        self.setFixedSize(1385, 946)
        self.setWindowTitle("PROJECT DELORES // MASTER NEURAL WORKSPACE")
        self.setStyleSheet(DARK_STYLESHEET)

        root = QWidget(self)
        self.setCentralWidget(root)
        main_layout = QVBoxLayout(root)
        main_layout.setContentsMargins(25, 20, 25, 20)
        main_layout.setSpacing(18)

        # =========================================================
        # 1. UPPER DECK: [ Left: Dialogue (3) ] | [ Center: 3D Avatar (3) ] | [ Right: EQ Deck (4) ]
        # =========================================================
        top_section = QHBoxLayout()
        top_section.setSpacing(18)

        # 1A. System Dialogue Stream (Upper-Left, 468px tall)
        self.console = ConsoleTranscriptModule()
        self.chat_edit = self.console.chat_edit
        top_section.addWidget(self.console, 3)

        # 1B. 3D OpenGL Wireframe Avatar Panel (Upper-Center, 468px tall)
        self.avatar_panel = QFrame()
        self.avatar_panel.setProperty("class", "panel")
        self.avatar_panel.setFixedHeight(468)
        self.avatar_panel.setMinimumWidth(380)
        av_layout = QVBoxLayout(self.avatar_panel)
        av_layout.setContentsMargins(12, 10, 12, 12)
        av_layout.setSpacing(6)

        self.av_title = QLabel("NEURAL AVATAR FEED // 3D OPENGL STREAM")
        self.av_title.setProperty("class", "panel-title")
        av_layout.addWidget(self.av_title, 0)

        self.avatar = WireframeAvatarWidget(
            obj_path=obj_path,
            config_path=config_path or "/python/bin/delores_avatar_config.json",
            enable_edit_keys=True,
        )
        # Match 3D viewport background color to Obsidian #020202
        if hasattr(self.avatar, "cfg"):
            self.avatar.cfg.bg_color = (0.008, 0.008, 0.008)
        av_layout.addWidget(self.avatar, 1)
        top_section.addWidget(self.avatar_panel, 3)

        # 1C. Expanded Persona Traits EQ Console (Upper-Right, 468px tall)
        self.traits = TraitSlidersModule(
            json_path=profile_target,
            chat_history=self.chat_history,
        )
        top_section.addWidget(self.traits, 4)

        main_layout.addLayout(top_section)

        # =========================================================
        # 2. LOWER DECK: [ Left: Webcam (1) ] | [ Right: Context Docs (1) ]
        # =========================================================
        bot_section = QHBoxLayout()
        bot_section.setSpacing(18)

        # 2A. Webcam Viewport with Camera Selector Dropdown, Pause & Circular Mute (Bottom-Left)
        self.webcam_viewport = WebcamWidget(face_id_service=self.id_service)
        self.camera = self.webcam_viewport
        bot_section.addWidget(self.webcam_viewport, 1)

        # 2B. Context Documents Drag & Drop Target (Bottom-Right)
        self.docs_pane = DropAreaWidget()
        bot_section.addWidget(self.docs_pane, 1)

        main_layout.addLayout(bot_section)

        # Bind Ctrl+C inside the GUI window (copies text if selected, otherwise exits)
        self.exit_shortcut = QShortcut(QKeySequence("Ctrl+C"), self)
        self.exit_shortcut.activated.connect(self._handle_ctrl_c_shortcut)

        # Connect Thread-safe Signals
        self.sig_update_text.connect(self.console._on_text_received)
        self.sig_camera_frame.connect(self.webcam_viewport.set_frame)

    # --- Original v4_delores_ui.py API & Convenience Methods ---

    @property
    def personality_data(self) -> dict[str, int]:
        return self.traits.personality_data

    @property
    def traits_modified(self) -> bool:
        return self.traits.traits_modified

    @traits_modified.setter
    def traits_modified(self, val: bool):
        self.traits.traits_modified = bool(val)

    def add_trait(self, trait_name: str, default_val: int = 50):
        self.traits.add_trait(trait_name, default_val)

    def update_text(self, name: str, text: str):
        self.console.update_text(name, text)

    def clear_text(self):
        self.console.clear_text()

    def log_sys(self, text: str):
        self.console.append_sys(text)

    def log_chat(self, role: str, content: str):
        self.console.append_chat(role, content)

    def get_contents(self) -> list[str]:
        return self.docs_pane.get_contents()

    def clear_documents(self):
        self.docs_pane.clear_documents()

    def play_wav(self, wav_path: str):
        if not self.isVisible():
            self._pending_calls.append(lambda: self.avatar.play_wav(wav_path))
        else:
            self.avatar.play_wav(wav_path)

    def play_audio_bytes(self, data: bytes, sample_rate: int = 24000):
        if not self.isVisible():
            self._pending_calls.append(lambda: self.avatar.play_audio_bytes(data, sample_rate))
        else:
            self.avatar.play_audio_bytes(data, sample_rate)

    def play_audio(self, audio_arr: np.ndarray, sample_rate: int = 24000):
        arr = np.asarray(audio_arr, dtype=np.float32).flatten()
        pcm_bytes = np.clip(arr * 32767.0, -32768, 32767).astype(np.int16).tobytes()
        self.play_audio_bytes(pcm_bytes, sample_rate=sample_rate)

    def play_audio_tensor(self, audio_tensor, sample_rate: int = 24000):
        arr = audio_tensor.detach().cpu().numpy().flatten()
        self.play_audio(arr, sample_rate=sample_rate)

    def _handle_ctrl_c_shortcut(self) -> None:
        if self.console.has_selection():
            self.console.copy_selection()
        else:
            self.shutdown("GUI Ctrl+C shortcut")

    def shutdown(self, reason: str = "Shutdown requested") -> None:
        self.window_is_open = False
        print(f"\n[SHUTDOWN] {reason}. Terminating all threads...")
        self.webcam_viewport.stop_stream()
        self.close()

    def closeEvent(self, event: QCloseEvent) -> None:
        self.window_is_open = False
        self.webcam_viewport.stop_stream()
        event.accept()

    def run(self, fullscreen: bool = False) -> int:
        if fullscreen:
            self.showFullScreen()
        else:
            self.show()

        if self._pending_calls:
            for fn in self._pending_calls:
                QTimer.singleShot(400, fn)
            self._pending_calls.clear()

        return self.app.exec()


# Alias UIModelClient for drop-in compatibility with v4_delores_ui.py
UIModelClient = DeloresModularDashboard


if __name__ == "__main__":
    target_obj = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_OBJ
    dash = DeloresModularDashboard(target_obj)
    sys.exit(dash.run())
