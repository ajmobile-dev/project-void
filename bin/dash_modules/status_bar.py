from PyQt6.QtCore import Qt, QTimer, QDateTime
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel


class StatusBarModule(QFrame):
    def __init__(self, node_name: str = "ZEUS-KIOSK", version: str = "v0.2", parent=None):
        super().__init__(parent)
        self.setFixedHeight(38)
        self.setStyleSheet("""
            QFrame {
                background-color: rgba(4, 12, 28, 230);
                border-bottom: 1px solid #1a4a75;
            }
            QLabel {
                color: #5ad7ff;
                font-family: Monospace;
                font-size: 12px;
                font-weight: bold;
                background: transparent;
                border: none;
            }
        """)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 0, 16, 0)

        self.lbl_title = QLabel(f"DELORES OS // {node_name} [{version}]")
        self.lbl_state = QLabel("STATE: ONLINE")
        self.lbl_clock = QLabel("")

        self.lbl_state.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_clock.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        layout.addWidget(self.lbl_title, 1)
        layout.addWidget(self.lbl_state, 1)
        layout.addWidget(self.lbl_clock, 1)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._update_clock)
        self._timer.start(1000)
        self._update_clock()

    def _update_clock(self):
        self.lbl_clock.setText(QDateTime.currentDateTime().toString("yyyy-MM-dd HH:mm:ss"))

    def set_speaking_state(self, speaking: bool):
        if speaking:
            self.lbl_state.setText("STATE: SPEAKING")
            self.lbl_state.setStyleSheet("color: #00ff88;")
        else:
            self.lbl_state.setText("STATE: ONLINE")
            self.lbl_state.setStyleSheet("color: #5ad7ff;")
