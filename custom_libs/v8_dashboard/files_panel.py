"""v8 dashboard: the Filesystem tab, copied from bin/v7_dashboard (FilesystemPanel and its helpers).

Top: a file browser. Bottom: the drop staging tree. Staging a file or folder emits drop_tree.pathsAdded; taking it
out emits pathsRemoved. v8 turns staged files into context for the next message (see v8_dashboard.files).
Copied unchanged apart from the imports, so v7 keeps its own copy (Andy: keep the originals untouched).
"""
from __future__ import annotations

import math
import os
import sys

from PySide6.QtCore import QDir, QFileInfo, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QFileIconProvider, QFileSystemModel, QFrame, QHBoxLayout, QHeaderView, QLabel, QListView, QPushButton, QSplitter, QStackedWidget, QStyle, QToolButton, QTreeView, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from PySide6.QtCore import QPointF  # noqa: E402

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".ico"}
LAZY_PLACEHOLDER_ROLE = Qt.ItemDataRole.UserRole + 2
ITEM_PATH_ROLE = Qt.ItemDataRole.UserRole + 1


def log(message: str) -> None:
    print(f"[v8 files] {message}", file=sys.stderr, flush=True)


def extract_pdf_text(pdf_path: str, max_chars: int = 1_000_000) -> str:
    """All the text of a PDF, page by page (as v6 reads it; the broker condenses what is too big)."""
    import fitz
    parts = []
    with fitz.open(pdf_path) as doc:
        for i, page in enumerate(doc):
            t = page.get_text("text").strip()
            if t:
                parts.append(f"--- [PAGE {i + 1}] ---\n{t}")
    return "\n\n".join(parts)[:max_chars]


def read_text_file(path: str, max_bytes: int = 2_000_000) -> str | None:
    """The text of a plain-text file of any name (.spec, .log, .md, code ...) or a Word .docx; None if it isn't
    text. Longer than max_bytes: the beginning. (As v6 reads it.)"""
    if path.lower().endswith(".docx"):
        import docx
        return "\n".join(p.text for p in docx.Document(path).paragraphs)
    with open(path, "rb") as f:
        data = f.read(max_bytes)
    if b"\x00" in data[:8192]:
        return None
    text = data.decode("utf-8", "replace")
    return None if text.count("�") > max(8, len(text) // 100) else text


SHARE_SKIP_DIRS = {".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv", ".idea", ".mypy_cache",
                   ".pytest_cache", ".ruff_cache", ".cache"}
SHARE_MAX_FILES = 100           # a folder: at most this many files go to the broker


def folder_files(folder: str) -> tuple[list[str], bool]:
    """The files under a folder, sorted, hidden ones and tool folders (.git, __pycache__, .venv ...) left out.
    (files, cut) where cut is True when there were more than SHARE_MAX_FILES."""
    out = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in SHARE_SKIP_DIRS)
        for name in sorted(files):
            if not name.startswith("."):
                out.append(os.path.join(root, name))
                if len(out) > SHARE_MAX_FILES:
                    return out[:SHARE_MAX_FILES], True
    return out, False


CLEAR_PINS_AFTER_SEND = True
ATTACH_SELECTION = True




def _format_size(num_bytes: int) -> str:
    if num_bytes < 0:
        return ""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if num_bytes < 1024 or unit == "TB":
            return f"{num_bytes:.0f} {unit}" if unit == "B" else f"{num_bytes:.1f} {unit}"
        num_bytes /= 1024.0
    return ""


def _make_view_icon(kind: str, color: QColor) -> QIcon:
    """Create sleek, minimal monochrome icons for tree, list, thumb, up, and remove."""
    size = 18
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(color, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    if kind == "tree":
        # Hierarchical tree branches
        p.drawLine(QPointF(4, 3.5), QPointF(4, 14.5))
        p.drawLine(QPointF(4, 5.5), QPointF(8, 5.5))
        p.drawLine(QPointF(4, 10.0), QPointF(8, 10.0))
        p.drawLine(QPointF(4, 14.5), QPointF(8, 14.5))
        p.drawLine(QPointF(10.5, 5.5), QPointF(15, 5.5))
        p.drawLine(QPointF(10.5, 10.0), QPointF(15, 10.0))
        p.drawLine(QPointF(10.5, 14.5), QPointF(15, 14.5))
    elif kind == "list":
        # Minimal horizontal list rows
        for y in (4.5, 9.0, 13.5):
            p.drawPoint(QPointF(3.5, y))
            p.drawLine(QPointF(6.5, y), QPointF(15.0, y))
    elif kind == "thumb":
        # 2x2 rounded thumbnail grid
        for x in (3.0, 10.2):
            for y in (3.0, 10.2):
                p.drawRoundedRect(QRectF(x, y, 4.8, 4.8), 1.2, 1.2)
    elif kind == "up":
        # Parent directory arrow
        p.drawLine(QPointF(9, 14.5), QPointF(9, 4.0))
        p.drawLine(QPointF(5, 8.0), QPointF(9, 4.0))
        p.drawLine(QPointF(13, 8.0), QPointF(9, 4.0))
    elif kind == "remove":
        # Crisp X icon
        p.drawLine(QPointF(5, 5), QPointF(13, 13))
        p.drawLine(QPointF(13, 5), QPointF(5, 13))
    elif kind == "sun":
        # Sleek minimal sun icon (light mode)
        cx, cy = 9.0, 9.0
        p.drawEllipse(QPointF(cx, cy), 3.1, 3.1)
        for deg in range(0, 360, 45):
            rad = math.radians(deg)
            p.drawLine(
                QPointF(cx + math.cos(rad) * 5.0, cy + math.sin(rad) * 5.0),
                QPointF(cx + math.cos(rad) * 6.8, cy + math.sin(rad) * 6.8),
            )
    elif kind == "moon":
        # Sleek minimal crescent moon icon (dark mode)
        outer = QPainterPath()
        outer.addEllipse(QPointF(9.2, 9.2), 5.6, 5.6)
        cutout = QPainterPath()
        cutout.addEllipse(QPointF(12.2, 6.6), 4.8, 4.8)
        crescent = outer.subtracted(cutout)
        p.drawPath(crescent)

    p.end()
    return QIcon(pm)


class ThumbnailIconProvider(QFileIconProvider):
    """Provides cached image thumbnails in Thumb View and standard icons otherwise."""

    def __init__(self) -> None:
        super().__init__()
        self._cache: dict[str, QIcon] = {}
        self.thumbnails_enabled = False

    def icon(self, arg):
        if self.thumbnails_enabled and isinstance(arg, QFileInfo) and arg.isFile():
            suffix = f".{arg.suffix().lower()}"
            if suffix in IMAGE_EXTENSIONS and arg.size() <= 10 * 1024 * 1024:
                path = arg.absoluteFilePath()
                cached = self._cache.get(path)
                if cached is not None:
                    return cached
                pm = QPixmap(path)
                if not pm.isNull():
                    scaled = pm.scaled(
                        64, 64,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    ic = QIcon(scaled)
                    if len(self._cache) > 256:
                        self._cache.clear()
                    self._cache[path] = ic
                    return ic
        return super().icon(arg)


class DropStagingTree(QTreeWidget):
    """FileZilla-style expandable tree staging area with per-row remove buttons."""

    itemsChanged = Signal(int)
    pathsAdded = Signal(list)           # a file or folder was staged: it goes to the model
    pathsRemoved = Signal(list)         # taken out of staging: the model lets go of it

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setColumnCount(3)
        self.setHeaderLabels(["Staged Item", "Size", ""])
        self.setAcceptDrops(True)
        self.setDragEnabled(False)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DropOnly)
        self.setDropIndicatorShown(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setUniformRowHeights(True)
        self.setAnimated(True)
        self.setIndentation(18)
        self.setRootIsDecorated(True)

        hdr = self.header()
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.setColumnWidth(2, 34)

        self._dark = False
        self._remove_icon = _make_view_icon("remove", QColor(95, 99, 104))
        self._remove_hover_icon = _make_view_icon("remove", QColor(217, 48, 37))
        self._folder_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_DirIcon)
        self._file_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_FileIcon)

        self.itemExpanded.connect(self._on_item_expanded)
        self._apply_style(drag_active=False)

    def set_dark_theme(self, dark: bool) -> None:
        self._dark = dark
        self._remove_icon = _make_view_icon(
            "remove", QColor(180, 186, 196) if dark else QColor(95, 99, 104)
        )
        self._apply_style(drag_active=False)
        # Refresh existing row remove button icons
        def _refresh(item: QTreeWidgetItem) -> None:
            btn = self.itemWidget(item, 2)
            if isinstance(btn, QToolButton):
                btn.setIcon(self._remove_icon)
            for i in range(item.childCount()):
                _refresh(item.child(i))
        for i in range(self.topLevelItemCount()):
            _refresh(self.topLevelItem(i))

    def _apply_style(self, drag_active: bool) -> None:
        if self._dark:
            border = "2px dashed #8ab4f8" if drag_active else "1px solid rgba(232, 234, 237, 0.14)"
            bg = "rgba(40, 52, 74, 0.97)" if drag_active else "rgba(30, 31, 32, 0.98)"
            fg = "#e3e3e3"
            sel_bg = "rgba(138, 180, 248, 0.22)"
            sel_fg = "#e3e3e3"
            hdr_bg = "rgba(38, 40, 43, 0.99)"
            hdr_fg = "#9aa0a6"
            hdr_bdr = "rgba(232, 234, 237, 0.10)"
        else:
            border = "2px dashed #1a73e8" if drag_active else "1px solid rgba(68, 71, 70, 0.14)"
            bg = "rgba(232, 240, 254, 0.97)" if drag_active else "rgba(255, 255, 255, 0.98)"
            fg = "#1f1f1f"
            sel_bg = "#e8f0fe"
            sel_fg = "#1f1f1f"
            hdr_bg = "rgba(241, 243, 244, 0.99)"
            hdr_fg = "#5f6368"
            hdr_bdr = "rgba(68, 71, 70, 0.12)"
        self.setStyleSheet(
            f"""
            QTreeWidget {{
                background: {bg};
                border: {border};
                border-radius: 10px;
                color: {fg};
                font-family: "Noto Sans", "Inter", sans-serif;
                font-size: 12px;
                outline: 0;
            }}
            QTreeWidget::item {{
                height: 22px;
                padding: 1px 4px;
            }}
            QTreeWidget::item:selected {{
                background: {sel_bg};
                color: {sel_fg};
            }}
            QHeaderView::section {{
                background: {hdr_bg};
                color: {hdr_fg};
                border: none;
                border-bottom: 1px solid {hdr_bdr};
                padding: 4px 8px;
                font-size: 11.5px;
                font-weight: 600;
            }}
            """
        )

    def _attach_remove_button(self, item: QTreeWidgetItem) -> None:
        btn = QToolButton(self)
        btn.setIcon(self._remove_icon)
        btn.setIconSize(QSize(14, 14))
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setToolTip("Remove from staging")
        btn.setAutoRaise(True)
        btn.setStyleSheet(
            """
            QToolButton {
                border: none;
                background: transparent;
                border-radius: 10px;
                padding: 2px;
            }
            QToolButton:hover {
                background: rgba(217, 48, 37, 0.12);
            }
            """
        )
        btn.clicked.connect(lambda _checked=False, target=item: self._remove_item(target))
        self.setItemWidget(item, 2, btn)

    def _remove_item(self, item: QTreeWidgetItem) -> None:
        path = item.data(0, ITEM_PATH_ROLE)
        parent = item.parent()
        if parent is not None:
            parent.removeChild(item)
        else:
            idx = self.indexOfTopLevelItem(item)
            if idx >= 0:
                self.takeTopLevelItem(idx)
        self.itemsChanged.emit(self.topLevelItemCount())
        if path:
            self.pathsRemoved.emit([path])

    def _make_entry_item(self, path: str, parent: QTreeWidgetItem | None = None) -> QTreeWidgetItem:
        info = QFileInfo(path)
        name = info.fileName() or path
        is_dir = info.isDir()
        size_text = "Folder" if is_dir else _format_size(info.size())

        item = QTreeWidgetItem([name, size_text, ""])
        item.setIcon(0, self._folder_icon if is_dir else self._file_icon)
        item.setToolTip(0, path)
        item.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        item.setData(0, ITEM_PATH_ROLE, path)

        if parent is None:
            self.addTopLevelItem(item)
        else:
            parent.addChild(item)
        self._attach_remove_button(item)

        if is_dir:
            # Add lazy placeholder so expanding loads directory contents on demand
            placeholder = QTreeWidgetItem(["Loading...", "", ""])
            placeholder.setData(0, LAZY_PLACEHOLDER_ROLE, True)
            item.addChild(placeholder)
        return item

    def _populate_folder_children(self, folder_item: QTreeWidgetItem) -> None:
        if folder_item.childCount() == 1 and folder_item.child(0).data(0, LAZY_PLACEHOLDER_ROLE):
            folder_item.takeChild(0)
        else:
            return

        folder_path = folder_item.data(0, ITEM_PATH_ROLE)
        if not folder_path:
            return

        try:
            entries = sorted(
                os.scandir(folder_path),
                key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.lower()),
            )
        except OSError:
            return

        for entry in entries:
            self._make_entry_item(entry.path, parent=folder_item)

    def _on_item_expanded(self, item: QTreeWidgetItem) -> None:
        self._populate_folder_children(item)

    def add_path(self, path: str) -> None:
        if not path or not os.path.exists(path):
            return
        norm = os.path.abspath(path)
        # Skip duplicate top-level entries
        for i in range(self.topLevelItemCount()):
            if self.topLevelItem(i).data(0, ITEM_PATH_ROLE) == norm:
                return
        item = self._make_entry_item(norm, parent=None)
        if os.path.isdir(norm):
            # Pre-populate immediate children so FileZilla-style expansion is instant
            self._populate_folder_children(item)
            item.setExpanded(True)
        self.itemsChanged.emit(self.topLevelItemCount())
        self.pathsAdded.emit([norm])

    def clear_all(self) -> None:
        paths = [self.topLevelItem(i).data(0, ITEM_PATH_ROLE) for i in range(self.topLevelItemCount())]
        self.clear()
        self.itemsChanged.emit(0)
        if paths:
            self.pathsRemoved.emit(paths)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self._apply_style(drag_active=True)
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self._apply_style(drag_active=False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        self._apply_style(drag_active=False)
        if not event.mimeData().hasUrls():
            event.ignore()
            return
        for url in event.mimeData().urls():
            if url.isLocalFile():
                self.add_path(url.toLocalFile())
        event.acceptProposedAction()


class FilesystemPanel(QWidget):
    """Split filesystem browser (top 50%) + FileZilla-style drop staging tree (bottom 50%)."""

    themeToggleRequested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.current_dir = "/"
        self._split_initialized = False
        self._dark = False

        self.setStyleSheet(
            """
            QWidget#FsRoot {
                background: rgba(248, 250, 253, 0.94);
                color: #1f1f1f;
                font-family: "Noto Sans", "Inter", sans-serif;
            }
            """
        )
        self.setObjectName("FsRoot")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.splitter = QSplitter(Qt.Orientation.Vertical, self)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(4)
        self.splitter.setStyleSheet(
            """
            QSplitter::handle {
                background: rgba(68, 71, 70, 0.16);
            }
            QSplitter::handle:hover {
                background: #1a73e8;
            }
            """
        )
        layout.addWidget(self.splitter)

        # ---- Top half: Filesystem browser ----
        top_pane = QWidget(self.splitter)
        top_layout = QVBoxLayout(top_pane)
        top_layout.setContentsMargins(8, 6, 8, 5)
        top_layout.setSpacing(4)

        # Toolbar: Up button + current path + [Tree | List | Thumb] icon toggles
        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(2, 0, 2, 0)
        toolbar.setSpacing(6)

        self.up_btn = QToolButton(top_pane)
        self.up_btn.setIcon(_make_view_icon("up", QColor(68, 71, 70)))
        self.up_btn.setIconSize(QSize(16, 16))
        self.up_btn.setToolTip("Up to parent directory")
        self.up_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.up_btn.setFixedSize(28, 28)
        self.up_btn.setStyleSheet(
            """
            QToolButton {
                border: 1px solid rgba(68, 71, 70, 0.14);
                border-radius: 7px;
                background: rgba(255, 255, 255, 0.85);
            }
            QToolButton:hover { background: #e8f0fe; border-color: rgba(26, 115, 232, 0.35); }
            QToolButton:disabled { opacity: 0.4; }
            """
        )
        self.up_btn.clicked.connect(self._go_up)
        toolbar.addWidget(self.up_btn)

        self.path_label = QLabel("/", top_pane)
        self.path_label.setStyleSheet(
            """
            QLabel {
                background: rgba(255, 255, 255, 0.85);
                border: 1px solid rgba(68, 71, 70, 0.14);
                border-radius: 7px;
                padding: 4px 10px;
                color: #1f1f1f;
                font-size: 12.5px;
                font-family: "Noto Sans Mono", monospace;
            }
            """
        )
        toolbar.addWidget(self.path_label, 1)

        # Three minimal, sleek view-mode icon buttons
        view_bar = QFrame(top_pane)
        view_bar.setStyleSheet(
            """
            QFrame {
                background: rgba(255, 255, 255, 0.85);
                border: 1px solid rgba(68, 71, 70, 0.14);
                border-radius: 8px;
            }
            """
        )
        vb_layout = QHBoxLayout(view_bar)
        vb_layout.setContentsMargins(2, 2, 2, 2)
        vb_layout.setSpacing(2)

        self.view_group = QButtonGroup(self)
        self.view_group.setExclusive(True)
        btn_style = """
            QToolButton {
                border: none;
                border-radius: 6px;
                background: transparent;
                padding: 4px;
            }
            QToolButton:hover { background: rgba(68, 71, 70, 0.08); }
            QToolButton:checked { background: #e8f0fe; }
        """
        for idx, (kind, tip) in enumerate(
            (("tree", "Tree view"), ("list", "List view"), ("thumb", "Thumbnail view"))
        ):
            b = QToolButton(view_bar)
            b.setCheckable(True)
            b.setIcon(_make_view_icon(kind, QColor(48, 52, 58)))
            b.setIconSize(QSize(16, 16))
            b.setFixedSize(28, 26)
            b.setToolTip(tip)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(btn_style)
            if idx == 0:
                b.setChecked(True)
            self.view_group.addButton(b, idx)
            vb_layout.addWidget(b)
        self.view_bar = view_bar
        self._view_buttons = [
            (self.view_group.button(0), "tree"),
            (self.view_group.button(1), "list"),
            (self.view_group.button(2), "thumb"),
        ]
        self.view_group.idClicked.connect(self._set_view_mode)
        toolbar.addWidget(view_bar)



        top_layout.addLayout(toolbar)

        # Shared QFileSystemModel rooted at /
        self.icon_provider = ThumbnailIconProvider()
        self.fs_model = QFileSystemModel(self)
        self.fs_model.setIconProvider(self.icon_provider)
        self.fs_model.setFilter(
            QDir.Filter.AllDirs | QDir.Filter.Files | QDir.Filter.NoDotAndDotDot
        )
        self.fs_model.setRootPath("/")

        view_qss = """
            QAbstractItemView {
                background: rgba(255, 255, 255, 0.92);
                border: 1px solid rgba(68, 71, 70, 0.14);
                border-radius: 10px;
                color: #1f1f1f;
                font-size: 13px;
                outline: 0;
            }
            QAbstractItemView::item:selected {
                background: #e8f0fe;
                color: #1f1f1f;
            }
            QHeaderView::section {
                background: rgba(241, 243, 244, 0.95);
                color: #5f6368;
                border: none;
                border-bottom: 1px solid rgba(68, 71, 70, 0.12);
                padding: 4px 8px;
                font-size: 11.5px;
                font-weight: 600;
            }
        """

        self.views_stack = QStackedWidget(top_pane)

        # 0: Tree view
        self.tree_view = QTreeView(self.views_stack)
        self.tree_view.setModel(self.fs_model)
        self.tree_view.setRootIndex(self.fs_model.index("/"))
        self.tree_view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree_view.setDragEnabled(True)
        self.tree_view.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.tree_view.setDefaultDropAction(Qt.DropAction.CopyAction)
        self.tree_view.setSortingEnabled(True)
        self.tree_view.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self.tree_view.setExpandsOnDoubleClick(False)
        self.tree_view.setColumnHidden(2, True)  # hide verbose Type column
        self.tree_view.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree_view.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree_view.header().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.tree_view.setStyleSheet(view_qss)
        self.tree_view.doubleClicked.connect(self._on_item_double_clicked)
        self.views_stack.addWidget(self.tree_view)

        # 1: List view
        self.list_view = QListView(self.views_stack)
        self.list_view.setModel(self.fs_model)
        self.list_view.setRootIndex(self.fs_model.index("/"))
        self.list_view.setViewMode(QListView.ViewMode.ListMode)
        self.list_view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list_view.setDragEnabled(True)
        self.list_view.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.list_view.setDefaultDropAction(Qt.DropAction.CopyAction)
        self.list_view.setSpacing(2)
        self.list_view.setStyleSheet(view_qss)
        self.list_view.doubleClicked.connect(self._on_item_double_clicked)
        self.views_stack.addWidget(self.list_view)

        # 2: Thumb view
        self.thumb_view = QListView(self.views_stack)
        self.thumb_view.setModel(self.fs_model)
        self.thumb_view.setRootIndex(self.fs_model.index("/"))
        self.thumb_view.setViewMode(QListView.ViewMode.IconMode)
        self.thumb_view.setResizeMode(QListView.ResizeMode.Adjust)
        self.thumb_view.setMovement(QListView.Movement.Static)
        self.thumb_view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.thumb_view.setDragEnabled(True)
        self.thumb_view.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.thumb_view.setDefaultDropAction(Qt.DropAction.CopyAction)
        self.thumb_view.setIconSize(QSize(38, 38))
        self.thumb_view.setGridSize(QSize(78, 68))
        self.thumb_view.setWordWrap(True)
        self.thumb_view.setStyleSheet(view_qss)
        self.thumb_view.doubleClicked.connect(self._on_item_double_clicked)
        self.views_stack.addWidget(self.thumb_view)

        top_layout.addWidget(self.views_stack, 1)

        # ---- Bottom half: Drag and drop staging area ----
        bottom_pane = QWidget(self.splitter)
        bottom_layout = QVBoxLayout(bottom_pane)
        bottom_layout.setContentsMargins(8, 5, 8, 6)
        bottom_layout.setSpacing(4)

        drop_hdr = QHBoxLayout()
        drop_hdr.setContentsMargins(2, 0, 2, 0)
        self.drop_title = QLabel("Drag & Drop Area (0 items)", bottom_pane)
        self.drop_title.setStyleSheet("font-size: 12.5px; font-weight: 600; color: #3c4043;")
        drop_hdr.addWidget(self.drop_title)
        drop_hdr.addStretch(1)

        self.clear_btn = QPushButton("Clear", bottom_pane)
        self.clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_btn.setStyleSheet(
            """
            QPushButton {
                border: 1px solid rgba(68, 71, 70, 0.16);
                border-radius: 6px;
                background: rgba(255, 255, 255, 0.85);
                color: #5f6368;
                padding: 2px 10px;
                font-size: 11.5px;
            }
            QPushButton:hover { background: #fce8e6; color: #d93025; border-color: rgba(217, 48, 37, 0.3); }
            """
        )
        drop_hdr.addWidget(self.clear_btn)
        bottom_layout.addLayout(drop_hdr)

        self.drop_tree = DropStagingTree(bottom_pane)
        self.drop_tree.itemsChanged.connect(self._on_staged_count_changed)
        self.clear_btn.clicked.connect(self.drop_tree.clear_all)
        bottom_layout.addWidget(self.drop_tree, 1)

        self.hint_label = QLabel(
            "Double-click a file or drag files/folders here to stage them",
            bottom_pane,
        )
        self.hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint_label.setStyleSheet("font-size: 11.5px; color: #5f6368;")
        bottom_layout.addWidget(self.hint_label)

        self.splitter.addWidget(top_pane)
        self.splitter.addWidget(bottom_pane)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 1)

        self._navigate_to("/")
        self.set_dark_theme(False)

    def set_dark_theme(self, dark: bool) -> None:
        self._dark = dark
        icon_col = QColor(210, 214, 222) if dark else QColor(48, 52, 58)
        self.up_btn.setIcon(_make_view_icon("up", icon_col))
        for btn, kind in self._view_buttons:
            btn.setIcon(_make_view_icon(kind, icon_col))


        if dark:
            root_bg = "rgba(19, 19, 20, 0.96)"
            surf_bg = "rgba(30, 31, 32, 0.98)"
            ctrl_bg = "rgba(30, 31, 32, 0.96)"
            fg = "#e3e3e3"
            muted = "#9aa0a6"
            bdr = "rgba(232, 234, 237, 0.14)"
            hover_bg = "rgba(232, 234, 237, 0.10)"
            checked_bg = "rgba(138, 180, 248, 0.22)"
            sel_bg = "rgba(138, 180, 248, 0.22)"
            hdr_bg = "rgba(38, 40, 43, 0.99)"
            hdr_bdr = "rgba(232, 234, 237, 0.10)"
            handle_bg = "rgba(232, 234, 237, 0.14)"
            handle_hover = "#8ab4f8"
        else:
            root_bg = "rgba(248, 250, 253, 0.96)"
            surf_bg = "rgba(255, 255, 255, 0.98)"
            ctrl_bg = "rgba(255, 255, 255, 0.96)"
            fg = "#1f1f1f"
            muted = "#5f6368"
            bdr = "rgba(68, 71, 70, 0.14)"
            hover_bg = "rgba(68, 71, 70, 0.08)"
            checked_bg = "#e8f0fe"
            sel_bg = "#e8f0fe"
            hdr_bg = "rgba(241, 243, 244, 0.99)"
            hdr_bdr = "rgba(68, 71, 70, 0.12)"
            handle_bg = "rgba(68, 71, 70, 0.16)"
            handle_hover = "#1a73e8"

        self.setStyleSheet(
            f"""
            QWidget#FsRoot {{
                background: {root_bg};
                color: {fg};
                font-family: "Noto Sans", "Inter", sans-serif;
            }}
            """
        )
        self.splitter.setStyleSheet(
            f"""
            QSplitter::handle {{ background: {handle_bg}; }}
            QSplitter::handle:hover {{ background: {handle_hover}; }}
            """
        )
        solo_btn_qss = f"""
            QToolButton {{
                border: 1px solid {bdr};
                border-radius: 7px;
                background: {ctrl_bg};
            }}
            QToolButton:hover {{ background: {hover_bg}; }}
            QToolButton:disabled {{ opacity: 0.4; }}
        """
        self.up_btn.setStyleSheet(solo_btn_qss)
        self.path_label.setStyleSheet(
            f"""
            QLabel {{
                background: {ctrl_bg};
                border: 1px solid {bdr};
                border-radius: 7px;
                padding: 4px 10px;
                color: {fg};
                font-size: 12.5px;
                font-family: "Noto Sans Mono", monospace;
            }}
            """
        )
        self.view_bar.setStyleSheet(
            f"""
            QFrame {{
                background: {ctrl_bg};
                border: 1px solid {bdr};
                border-radius: 8px;
            }}
            """
        )
        seg_btn_qss = f"""
            QToolButton {{
                border: none;
                border-radius: 6px;
                background: transparent;
                padding: 4px;
            }}
            QToolButton:hover {{ background: {hover_bg}; }}
            QToolButton:checked {{ background: {checked_bg}; }}
        """
        for btn, _ in self._view_buttons:
            btn.setStyleSheet(seg_btn_qss)

        view_qss = f"""
            QAbstractItemView {{
                background: {surf_bg};
                border: 1px solid {bdr};
                border-radius: 10px;
                color: {fg};
                font-size: 12px;
                outline: 0;
            }}
            QAbstractItemView::item {{
                height: 22px;
            }}
            QAbstractItemView::item:selected {{
                background: {sel_bg};
                color: {fg};
            }}
            QHeaderView::section {{
                background: {hdr_bg};
                color: {muted};
                border: none;
                border-bottom: 1px solid {hdr_bdr};
                padding: 4px 8px;
                font-size: 11.5px;
                font-weight: 600;
            }}
        """
        self.tree_view.setStyleSheet(view_qss)
        self.list_view.setStyleSheet(view_qss)
        self.thumb_view.setStyleSheet(view_qss)

        self.drop_title.setStyleSheet(f"font-size: 12.5px; font-weight: 600; color: {fg};")
        self.hint_label.setStyleSheet(f"font-size: 11.5px; color: {muted};")
        self.clear_btn.setStyleSheet(
            f"""
            QPushButton {{
                border: 1px solid {bdr};
                border-radius: 6px;
                background: {ctrl_bg};
                color: {muted};
                padding: 2px 10px;
                font-size: 11.5px;
            }}
            QPushButton:hover {{ background: rgba(217, 48, 37, 0.14); color: #f28b82; border-color: rgba(217, 48, 37, 0.35); }}
            """
            if dark
            else f"""
            QPushButton {{
                border: 1px solid {bdr};
                border-radius: 6px;
                background: {ctrl_bg};
                color: {muted};
                padding: 2px 10px;
                font-size: 11.5px;
            }}
            QPushButton:hover {{ background: #fce8e6; color: #d93025; border-color: rgba(217, 48, 37, 0.3); }}
            """
        )
        self.drop_tree.set_dark_theme(dark)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.height() > 0:
            half = self.height() // 2
            self.splitter.setSizes([half, self.height() - half])
            self._split_initialized = True

    def _set_view_mode(self, mode_idx: int) -> None:
        self.icon_provider.thumbnails_enabled = mode_idx == 2
        self.views_stack.setCurrentIndex(mode_idx)
        # Keep all views synced to the current directory
        idx = self.fs_model.index(self.current_dir)
        self.tree_view.setRootIndex(idx)
        self.list_view.setRootIndex(idx)
        self.thumb_view.setRootIndex(idx)

    def _navigate_to(self, path: str) -> None:
        norm = os.path.abspath(path)
        if not os.path.isdir(norm):
            return
        self.current_dir = norm
        self.path_label.setText(norm)
        self.up_btn.setEnabled(norm != "/")
        idx = self.fs_model.index(norm)
        self.tree_view.setRootIndex(idx)
        self.list_view.setRootIndex(idx)
        self.thumb_view.setRootIndex(idx)

    def _go_up(self) -> None:
        parent = os.path.dirname(self.current_dir.rstrip("/")) or "/"
        self._navigate_to(parent)

    def _on_item_double_clicked(self, index) -> None:
        path = self.fs_model.filePath(index)
        if not path:
            return
        if os.path.isdir(path):
            self._navigate_to(path)
        elif os.path.isfile(path):
            # Files are never opened externally; double-click adds them to the drop area
            self.drop_tree.add_path(path)

    def _on_staged_count_changed(self, count: int) -> None:
        noun = "item" if count == 1 else "items"
        self.drop_title.setText(f"Drag & Drop Area ({count} {noun})")
        self.hint_label.setVisible(count == 0)



