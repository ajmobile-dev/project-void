#!/python/.venv/bin/python
import os
import sys
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QSurfaceFormat
from PyQt6.QtWidgets import QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout

from dash_modules import (
    StatusBarModule,
    ConsoleTranscriptModule,
    WireframeAvatarWidget,
    TraitSlidersModule,
)

os.environ["QT_WAYLAND_DISABLE_WINDOWDECORATION"] = "1"

DEFAULT_OBJ = (
    "/root/Desktop/generated/Meshy_AI_Clay_Sculpture_Bust_3D_20261118_generate_obj/"
    "Meshy_AI_Clay_Sculpture_Bust_3D_20261118_generate.obj"
)


class DeloresModularDashboard(QMainWindow):
    def __init__(self, obj_path: str):
        super().__init__()
        self.setWindowTitle("DeloresOS v0.2")
        self.setStyleSheet("QMainWindow { background-color: #050d24; }")

        root = QWidget(self)
        self.setCentralWidget(root)
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # 1. Instantiate Modules
        self.status_bar = StatusBarModule(node_name="ZEUS", version="v0.2")
        self.console = ConsoleTranscriptModule()
        self.avatar = WireframeAvatarWidget(
            obj_path=obj_path,
            config_path="/python/bin/delores_avatar_config.json",
            enable_edit_keys=True,
        )
        self.traits = TraitSlidersModule()

        # 2. Assemble Workspace Layout (Left: Console | Center: 3D Avatar | Right: Traits)
        workspace = QHBoxLayout()
        workspace.setContentsMargins(12, 12, 12, 12)
        workspace.setSpacing(12)

        workspace.addWidget(self.console, stretch=0)
        workspace.addWidget(self.avatar, stretch=1)
        workspace.addWidget(self.traits, stretch=0, alignment=Qt.AlignmentFlag.AlignTop)

        root_layout.addWidget(self.status_bar)
        root_layout.addLayout(workspace, stretch=1)

        # 3. Wire Inter-Module Signals & PostgreSQL Hooks
        self.avatar.speechStarted.connect(lambda: self.status_bar.set_speaking_state(True))
        self.avatar.speechFinished.connect(lambda: self.status_bar.set_speaking_state(False))
        self.avatar.calibrationSaved.connect(
            lambda path, cfg: self.console.append_sys(f"Saved 3D lip-sync calibration -> {os.path.basename(path)}")
        )
        self.traits.traitsCommitted.connect(
            lambda t: self.console.append_sys(f"Traits updated: {t}")
        )

        self.console.append_sys("DeloresOS modular dashboard initialized.")
        self.console.append_sys("Click 3D avatar and press 'D' for live lip-sync calibration.")
