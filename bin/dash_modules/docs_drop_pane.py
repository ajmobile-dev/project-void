import os
from io import BytesIO
from PyQt6.QtCore import Qt, pyqtSignal as Signal
from PyQt6.QtWidgets import (
    QFrame,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QWidget,
    QPushButton,
)

try:
    import fitz
except ImportError:
    fitz = None

try:
    from PIL import Image
except ImportError:
    Image = None


def extract_pdf_text(pdf_path: str, max_chars: int = 30000) -> str:
    """Extracts raw text stream across all pages in the PDF."""
    if fitz is None:
        return ""
    doc = fitz.open(pdf_path)
    text_parts = []
    for page_idx, page in enumerate(doc):
        page_text = page.get_text("text").strip()
        if page_text:
            text_parts.append(f"--- [PAGE {page_idx + 1}] ---\n{page_text}")
    full_document = "\n\n".join(text_parts)
    return full_document[:max_chars]


class DropAreaWidget(QFrame):
    """
    Complete Bottom-Right Context Docs Archive Resource Target from v4_delores_ui.py:
    - Accepts drag-and-drop local files
    - Displays >> FILENAME rows with red 'X' delete buttons
    - Emits fileAdded(filepath) so external Pyro5/LLM handlers can process PDFs/images
    """
    files_dropped = Signal(list)
    fileAdded = Signal(str)
    fileRemoved = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("class", "panel")
        self.setAcceptDrops(True)
        self.dropped_files: list[str] = []

        d_layout = QVBoxLayout(self)
        d_layout.setContentsMargins(10, 8, 10, 10)

        self.d_title = QLabel("CONTEXT DOCS ARCHIVE RESOURCE TARGET")
        self.d_title.setProperty("class", "panel-title")
        d_layout.addWidget(self.d_title)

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

        self.files_dropped.connect(self._on_files_dropped)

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

    def _on_files_dropped(self, paths: list):
        for p in paths:
            norm = os.path.abspath(p)
            if norm not in self.dropped_files:
                self.dropped_files.append(norm)
                self.fileAdded.emit(norm)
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
            self.fileRemoved.emit(filepath)
            self._refresh_doc_list()

    def get_contents(self) -> list[str]:
        return list(self.dropped_files)

    def clear_documents(self):
        self.dropped_files.clear()
        self._refresh_doc_list()
