from PyQt6.QtCore import pyqtSignal as Signal
from PyQt6.QtGui import QTextCursor
from PyQt6.QtWidgets import QFrame, QVBoxLayout, QLabel, QPlainTextEdit


class ConsoleTranscriptModule(QFrame):
    sig_update_text = Signal(str)

    def __init__(
        self,
        title: str = "INFERENCE CONTEXT BUILDER // SYSTEM DIALOGUE STREAM",
        parent=None,
    ):
        super().__init__(parent)
        self.setProperty("class", "panel")
        self.setFixedHeight(468)

        c_layout = QVBoxLayout(self)
        c_layout.setContentsMargins(12, 10, 12, 12)

        self.c_title = QLabel(title)
        self.c_title.setProperty("class", "panel-title")
        c_layout.addWidget(self.c_title)

        self.chat_edit = QPlainTextEdit()
        self.chat_edit.setReadOnly(True)
        c_layout.addWidget(self.chat_edit)

        self.sig_update_text.connect(self._on_text_received)

    def _on_text_received(self, text: str):
        self.chat_edit.appendPlainText(text)
        self.chat_edit.moveCursor(QTextCursor.MoveOperation.End)

    def update_text(self, name: str, text: str):
        self.sig_update_text.emit(f"{name}: {text}\n")

    def append_sys(self, text: str):
        self.sig_update_text.emit(f"[SYSTEM]: {text}")

    def append_chat(self, role: str, content: str):
        self.update_text(role, content)

    def clear_text(self):
        self.chat_edit.clear()

    def clear_log(self):
        self.chat_edit.clear()

    def has_selection(self) -> bool:
        return self.chat_edit.textCursor().hasSelection()

    def copy_selection(self):
        self.chat_edit.copy()
