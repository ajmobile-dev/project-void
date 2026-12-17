"""v8 dashboard: the Browser tab. A copy of custom_libs/browser_panel.py (v7's panel), which is not changed.

Taken out at Andy's word (12-15): everything that read the page for the model. No script is injected into pages
(no pins, no "Ask Void about this" menu item, no selection notes), and there is no page text, HTML, page map or
action runner. The model sees a page only when it is marked: the PDF check mark beside DevTools marks the current
tab, and while it is checked the dash prints that page to PDF and sends it with each message
(custom_libs/v8_dashboard/page_pdf.py).
"""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import quote_plus

from PySide6.QtCore import QMarginsF, Qt, QUrl, Signal
from PySide6.QtGui import QKeySequence, QPageLayout, QPageSize, QShortcut
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)


DEFAULT_HOME_URL = os.environ.get("V7_BROWSER_HOME", "https://www.google.com")
PROFILE_STORAGE_DIR = Path("/python/void-chrome-cache")  # storage/ (cookies, logins) + cache/; git-excluded (Andy, 12-11)



class _BrowserWebPage(QWebEnginePage):
    """WebEngine page that shares the browser profile and handles basic permissions."""

    def __init__(self, profile: QWebEngineProfile, parent=None) -> None:
        super().__init__(profile, parent)
        self.featurePermissionRequested.connect(self._on_permission)

    def _on_permission(self, origin: QUrl, feature: QWebEnginePage.Feature) -> None:
        if feature in (
            QWebEnginePage.Feature.ClipboardReadWrite,
            QWebEnginePage.Feature.DesktopVideoCapture,
        ):
            self.setFeaturePermission(
                origin, feature, QWebEnginePage.PermissionPolicy.PermissionGrantedByUser
            )
        else:
            self.setFeaturePermission(
                origin, feature, QWebEnginePage.PermissionPolicy.PermissionDeniedByUser
            )


class _TabbedWebView(QWebEngineView):
    """Single browser tab view that routes popups / target=_blank into new inner tabs."""

    def __init__(self, browser: "BrowserPanel", profile: QWebEngineProfile, parent=None) -> None:
        super().__init__(parent)
        self._browser = browser
        self.tab_id = browser._next_tab
        browser._next_tab += 1
        self.pdf_marked = False         # v8: this tab's page goes to the model as a PDF while marked
        page = _BrowserWebPage(profile, self)
        self.setPage(page)
        s = self.settings()
        s.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, True)
        s.setAttribute(QWebEngineSettings.WebAttribute.LocalStorageEnabled, True)
        s.setAttribute(QWebEngineSettings.WebAttribute.PluginsEnabled, True)
        s.setAttribute(QWebEngineSettings.WebAttribute.FullScreenSupportEnabled, False)
        s.setAttribute(QWebEngineSettings.WebAttribute.ScrollAnimatorEnabled, True)

    def createWindow(self, window_type: QWebEnginePage.WebWindowType) -> QWebEngineView:
        return self._browser.add_tab()


class BrowserPanel(QWidget):
    """Multi-tab Chromium browser with toggleable DevTools and the PDF mark (no page-reading hooks)."""

    urlChanged = Signal(str)
    pdfMarkChanged = Signal()       # a tab was marked or unmarked, or a marked tab closed
    titleChanged = Signal(str)

    def __init__(self, parent=None, home_url: str = DEFAULT_HOME_URL) -> None:
        super().__init__(parent)
        self.setObjectName("BrowserPanelRoot")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        self.home_url = home_url
        self._dark_theme = False
        self._loading = False
        self._inspected_page: QWebEnginePage | None = None

        # Persistent shared Chromium profile across all inner tabs
        PROFILE_STORAGE_DIR.mkdir(parents=True, exist_ok=True)
        self.profile = QWebEngineProfile("v7_dashboard_browser", self)
        self._next_tab = 1
        self.profile.setPersistentStoragePath(str(PROFILE_STORAGE_DIR / "storage"))
        self.profile.setCachePath(str(PROFILE_STORAGE_DIR / "cache"))
        self.profile.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.AllowPersistentCookies
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # --- Navigation toolbar ---
        self.nav_bar = QFrame(self)
        self.nav_bar.setObjectName("BrowserNavBar")
        nav_layout = QHBoxLayout(self.nav_bar)
        nav_layout.setContentsMargins(8, 6, 8, 6)
        nav_layout.setSpacing(4)

        self.back_btn = QToolButton(self.nav_bar)
        self.back_btn.setText("←")
        self.back_btn.setToolTip("Back")
        self.back_btn.setFixedSize(28, 28)

        self.fwd_btn = QToolButton(self.nav_bar)
        self.fwd_btn.setText("→")
        self.fwd_btn.setToolTip("Forward")
        self.fwd_btn.setFixedSize(28, 28)

        self.reload_btn = QToolButton(self.nav_bar)
        self.reload_btn.setText("⟳")
        self.reload_btn.setToolTip("Reload / Stop")
        self.reload_btn.setFixedSize(28, 28)

        self.home_btn = QToolButton(self.nav_bar)
        self.home_btn.setText("⌂")
        self.home_btn.setToolTip("Home")
        self.home_btn.setFixedSize(28, 28)

        self.url_bar = QLineEdit(self.nav_bar)
        self.url_bar.setObjectName("BrowserUrlBar")
        self.url_bar.setPlaceholderText("Enter URL or search...")
        self.url_bar.setFixedHeight(28)

        self.devtools_btn = QPushButton("DevTools", self.nav_bar)
        self.devtools_btn.setObjectName("BrowserDevToolsBtn")
        self.devtools_btn.setCheckable(True)
        self.devtools_btn.setToolTip("Toggle Chromium Developer Tools (F12 / Ctrl+Shift+I)")
        self.devtools_btn.setFixedHeight(28)

        # v8: the PDF mark. Checked = this tab's page goes to the model as a PDF with each message.
        self.pdf_btn = QPushButton(self.nav_bar)
        self.pdf_btn.setObjectName("BrowserPdfMark")
        self.pdf_btn.setCheckable(True)
        self.pdf_btn.setFixedHeight(28)
        self.pdf_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pdf_btn.setToolTip("Mark this page: while checked, it is printed to PDF and sent to the model "
                                "with each message")
        self._pdf_label(False)

        for btn in (self.back_btn, self.fwd_btn, self.reload_btn, self.home_btn):
            btn.setObjectName("BrowserNavBtn")
            nav_layout.addWidget(btn)
        nav_layout.addWidget(self.url_bar, 1)
        nav_layout.addWidget(self.devtools_btn)
        nav_layout.addWidget(self.pdf_btn)
        root.addWidget(self.nav_bar)

        # --- Main splitter: Browser tabs (top/left) + DevTools drawer (bottom/right) ---
        self.splitter = QSplitter(Qt.Orientation.Vertical, self)
        self.splitter.setObjectName("BrowserSplitter")
        self.splitter.setHandleWidth(4)
        self.splitter.setChildrenCollapsible(False)

        # Inner browser tab widget (independent of v7_dashboard main tabs)
        self.tabs = QTabWidget(self.splitter)
        self.tabs.setObjectName("BrowserTabs")
        self.tabs.setDocumentMode(True)
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setElideMode(Qt.TextElideMode.ElideRight)

        self.new_tab_btn = QToolButton(self.tabs)
        self.new_tab_btn.setObjectName("BrowserNewTabBtn")
        self.new_tab_btn.setText("+")
        self.new_tab_btn.setToolTip("New Tab (Ctrl+T)")
        self.new_tab_btn.setFixedSize(26, 26)
        self.new_tab_btn.clicked.connect(lambda: self.add_tab(self.home_url))
        self.tabs.setCornerWidget(self.new_tab_btn, Qt.Corner.TopRightCorner)

        # Toggleable Chromium DevTools container
        self.devtools_container = QFrame(self.splitter)
        self.devtools_container.setObjectName("BrowserDevToolsPane")
        dt_layout = QVBoxLayout(self.devtools_container)
        dt_layout.setContentsMargins(0, 0, 0, 0)
        dt_layout.setSpacing(0)

        self.devtools_header = QFrame(self.devtools_container)
        self.devtools_header.setObjectName("BrowserDevToolsHeader")
        dt_hdr = QHBoxLayout(self.devtools_header)
        dt_hdr.setContentsMargins(10, 3, 6, 3)
        dt_hdr.setSpacing(6)
        self.devtools_title = QLabel("Developer Tools", self.devtools_header)
        self.devtools_title.setObjectName("BrowserDevToolsTitle")
        self.dock_toggle_btn = QToolButton(self.devtools_header)
        self.dock_toggle_btn.setObjectName("BrowserNavBtn")
        self.dock_toggle_btn.setText("⇄")
        self.dock_toggle_btn.setToolTip("Switch DevTools dock (Bottom / Side)")
        self.dock_toggle_btn.setFixedSize(22, 22)
        self.devtools_close_btn = QToolButton(self.devtools_header)
        self.devtools_close_btn.setObjectName("BrowserNavBtn")
        self.devtools_close_btn.setText("×")
        self.devtools_close_btn.setToolTip("Close Developer Tools")
        self.devtools_close_btn.setFixedSize(22, 22)
        dt_hdr.addWidget(self.devtools_title)
        dt_hdr.addStretch(1)
        dt_hdr.addWidget(self.dock_toggle_btn)
        dt_hdr.addWidget(self.devtools_close_btn)
        dt_layout.addWidget(self.devtools_header)

        self.devtools_view = QWebEngineView(self.devtools_container)
        self.devtools_page = QWebEnginePage(self.profile, self.devtools_view)
        self.devtools_view.setPage(self.devtools_page)
        dt_layout.addWidget(self.devtools_view, 1)
        self.devtools_container.hide()

        self.splitter.addWidget(self.tabs)
        self.splitter.addWidget(self.devtools_container)
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 2)
        root.addWidget(self.splitter, 1)

        # Wire navigation & tab events
        self.back_btn.clicked.connect(lambda: self.current_view() and self.current_view().back())
        self.fwd_btn.clicked.connect(lambda: self.current_view() and self.current_view().forward())
        self.reload_btn.clicked.connect(self._on_reload_or_stop)
        self.home_btn.clicked.connect(lambda: self.open_url(self.home_url))
        self.url_bar.returnPressed.connect(self._navigate_from_bar)
        self.devtools_btn.toggled.connect(self.set_devtools_visible)
        self.pdf_btn.toggled.connect(self._set_pdf_mark)
        self.dock_toggle_btn.clicked.connect(self._toggle_devtools_dock)
        self.devtools_close_btn.clicked.connect(lambda: self.devtools_btn.setChecked(False))
        self.tabs.tabCloseRequested.connect(self._close_tab)
        self.tabs.currentChanged.connect(self._on_tab_changed)

        # Scoped keyboard shortcuts (only active when focus is inside the browser drawer)
        for seq, fn in (
            ("F12", self.devtools_btn.toggle),
            ("Ctrl+Shift+I", self.devtools_btn.toggle),
            ("Ctrl+T", lambda: self.add_tab(self.home_url)),
            ("Ctrl+W", lambda: self._close_tab(self.tabs.currentIndex())),
            ("Ctrl+L", self._focus_url_bar),
            ("Ctrl+R", lambda: self.current_view() and self.current_view().reload()),
        ):
            sc = QShortcut(QKeySequence(seq), self)
            sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            sc.activated.connect(fn)

        self.set_dark_theme(False)
        self.add_tab(self.home_url)

    # -------------------------------------------------------------- tab API

    def current_view(self) -> _TabbedWebView | None:
        w = self.tabs.currentWidget()
        return w if isinstance(w, _TabbedWebView) else None

    def current_url(self) -> str:
        view = self.current_view()
        return view.url().toString() if view else ""

    def current_title(self) -> str:
        view = self.current_view()
        return view.title() if view else ""

    def open_url(self, url_or_query: str) -> None:
        view = self.current_view() or self.add_tab()
        view.setUrl(self._coerce_url(url_or_query))

    def add_tab(self, url: str | None = None) -> _TabbedWebView:
        view = _TabbedWebView(self, self.profile, self.tabs)
        idx = self.tabs.addTab(view, "New Tab")
        self.tabs.setCurrentIndex(idx)

        view.titleChanged.connect(lambda title, v=view: self._on_view_title(v, title))
        view.urlChanged.connect(lambda qurl, v=view: self._on_view_url(v, qurl))
        view.loadStarted.connect(lambda v=view: self._on_view_load_state(v, True))
        view.loadFinished.connect(lambda _ok, v=view: self._on_view_load_state(v, False))
        view.renderProcessTerminated.connect(
            lambda _status, _code, v=view: v.reload()
        )

        if url:
            view.setUrl(self._coerce_url(url))
        return view

    def _close_tab(self, index: int) -> None:
        if index < 0 or index >= self.tabs.count():
            return
        if self.tabs.count() <= 1:
            # Keep at least one tab open; reset it to home
            self.open_url(self.home_url)
            return
        widget = self.tabs.widget(index)
        marked = getattr(widget, "pdf_marked", False)
        if isinstance(widget, _TabbedWebView) and widget.page() is self._inspected_page:
            self._detach_devtools()
        self.tabs.removeTab(index)
        if marked:
            self.pdfMarkChanged.emit()
        if widget is not None:
            widget.deleteLater()

    def _on_tab_changed(self, index: int) -> None:
        view = self.tabs.widget(index)
        if not isinstance(view, _TabbedWebView):
            return
        self.pdf_btn.blockSignals(True)
        self.pdf_btn.setChecked(view.pdf_marked)
        self.pdf_btn.blockSignals(False)
        self._pdf_label(view.pdf_marked)
        url_str = view.url().toString()
        self.url_bar.setText(url_str)
        self.url_bar.setCursorPosition(0)
        self._update_nav_buttons(view)
        if self.devtools_btn.isChecked():
            self._attach_devtools(view)
        self.urlChanged.emit(url_str)
        self.titleChanged.emit(view.title())

    def _on_view_title(self, view: _TabbedWebView, title: str) -> None:
        idx = self.tabs.indexOf(view)
        if idx >= 0:
            label = (title or "New Tab").strip()
            self.tabs.setTabText(idx, label[:22] + ("…" if len(label) > 22 else ""))
            self.tabs.setTabToolTip(idx, label)
        if view is self.current_view():
            self.titleChanged.emit(title)

    def _on_view_url(self, view: _TabbedWebView, qurl: QUrl) -> None:
        if view is self.current_view():
            url_str = qurl.toString()
            if not self.url_bar.hasFocus():
                self.url_bar.setText(url_str)
                self.url_bar.setCursorPosition(0)
            self._update_nav_buttons(view)
            self.urlChanged.emit(url_str)

    def _on_view_load_state(self, view: _TabbedWebView, loading: bool) -> None:
        if view is self.current_view():
            self._loading = loading
            self.reload_btn.setText("×" if loading else "⟳")
            self._update_nav_buttons(view)

    def _update_nav_buttons(self, view: _TabbedWebView) -> None:
        hist = view.history()
        self.back_btn.setEnabled(hist.canGoBack())
        self.fwd_btn.setEnabled(hist.canGoForward())

    def _on_reload_or_stop(self) -> None:
        view = self.current_view()
        if not view:
            return
        if self._loading:
            view.stop()
        else:
            view.reload()

    def _focus_url_bar(self) -> None:
        self.url_bar.setFocus()
        self.url_bar.selectAll()

    def _navigate_from_bar(self) -> None:
        text = self.url_bar.text().strip()
        if not text:
            return
        self.open_url(text)

    @staticmethod
    def _coerce_url(text: str) -> QUrl:
        s = text.strip()
        if s.startswith(("http://", "https://", "file://", "about:", "chrome://")):
            return QUrl(s)
        if " " not in s and ("." in s or s.startswith("localhost")):
            return QUrl("https://" + s)
        return QUrl(f"https://www.google.com/search?q={quote_plus(s)}")

    # ------------------------------------------------------------ DevTools

    def set_devtools_visible(self, visible: bool) -> None:
        if visible:
            view = self.current_view()
            if view is not None:
                self._attach_devtools(view)
            self.devtools_container.show()
            total = (
                self.splitter.height()
                if self.splitter.orientation() == Qt.Orientation.Vertical
                else self.splitter.width()
            )
            if total > 0:
                self.splitter.setSizes([int(total * 0.58), int(total * 0.42)])
        else:
            self._detach_devtools()
            self.devtools_container.hide()

    def _toggle_devtools_dock(self) -> None:
        is_vert = self.splitter.orientation() == Qt.Orientation.Vertical
        self.splitter.setOrientation(
            Qt.Orientation.Horizontal if is_vert else Qt.Orientation.Vertical
        )
        total = self.splitter.width() if is_vert else self.splitter.height()
        if total > 0:
            self.splitter.setSizes([int(total * 0.58), int(total * 0.42)])

    def _attach_devtools(self, view: _TabbedWebView) -> None:
        if self._inspected_page is view.page():
            return
        self._detach_devtools()
        self._inspected_page = view.page()
        self._inspected_page.setDevToolsPage(self.devtools_page)

    def _detach_devtools(self) -> None:
        if self._inspected_page is not None:
            try:
                self._inspected_page.setDevToolsPage(None)
            except RuntimeError:
                pass
            self._inspected_page = None

    # ------------------------------------------------ AI Screen-Read Hooks

    # ------------------------------------------------------------ PDF mark

    def _pdf_label(self, on: bool) -> None:
        self.pdf_btn.setText(("✓  " if on else "") + "PDF")

    def _set_pdf_mark(self, on: bool) -> None:
        view = self.current_view()
        if view is None:
            return
        view.pdf_marked = bool(on)
        self._pdf_label(view.pdf_marked)
        self.pdfMarkChanged.emit()

    def marked_views(self) -> list:
        return [v for v in (self.tabs.widget(i) for i in range(self.tabs.count()))
                if isinstance(v, _TabbedWebView) and v.pdf_marked]

    @staticmethod
    def print_pdf(view, callback) -> None:
        """Print the tab's page (as it is now) to PDF, A4 portrait; callback(bytes) (empty on failure)."""
        layout = QPageLayout(QPageSize(QPageSize.PageSizeId.A4), QPageLayout.Orientation.Portrait,
                             QMarginsF(10, 10, 10, 10), QPageLayout.Unit.Millimeter)
        view.page().printToPdf(lambda data: callback(bytes(data) if data else b""), layout)

    # --------------------------------------------------------------- theme

    def set_dark_theme(self, dark: bool) -> None:
        self._dark_theme = bool(dark)
        if dark:
            bg = "rgba(19, 19, 20, 0.96)"
            bar_bg = "rgba(28, 30, 34, 0.98)"
            input_bg = "rgba(18, 19, 22, 0.98)"
            tab_bg = "rgba(32, 34, 38, 0.95)"
            tab_sel = "rgba(48, 52, 60, 0.98)"
            border = "rgba(255, 255, 255, 0.12)"
            fg = "#E8EAED"
            muted = "#9AA0A6"
            accent = "#8AB4F8"
            hover = "rgba(255, 255, 255, 0.10)"
            checked_bg = "rgba(138, 180, 248, 0.22)"
            on_accent = "#131314"
        else:
            bg = "rgba(248, 250, 253, 0.96)"
            bar_bg = "rgba(238, 242, 248, 0.98)"
            input_bg = "rgba(255, 255, 255, 0.98)"
            tab_bg = "rgba(226, 232, 242, 0.95)"
            tab_sel = "rgba(255, 255, 255, 0.98)"
            border = "rgba(0, 0, 0, 0.12)"
            fg = "#202124"
            muted = "#5F6368"
            accent = "#1A73E8"
            hover = "rgba(0, 0, 0, 0.07)"
            checked_bg = "rgba(26, 115, 232, 0.16)"
            on_accent = "#FFFFFF"

        self.setStyleSheet(
            f"""
            QWidget#BrowserPanelRoot {{
                background: {bg};
                color: {fg};
            }}
            QFrame#BrowserNavBar {{
                background: {bar_bg};
                border-bottom: 1px solid {border};
            }}
            QToolButton#BrowserNavBtn, QToolButton#BrowserNewTabBtn {{
                background: transparent;
                color: {fg};
                border: 1px solid transparent;
                border-radius: 6px;
                font-size: 13px;
                font-weight: 500;
            }}
            QToolButton#BrowserNavBtn:hover, QToolButton#BrowserNewTabBtn:hover {{
                background: {hover};
            }}
            QToolButton#BrowserNavBtn:disabled {{
                color: {muted};
            }}
            QLineEdit#BrowserUrlBar {{
                background: {input_bg};
                color: {fg};
                border: 1px solid {border};
                border-radius: 14px;
                padding: 0 12px;
                font-size: 12px;
            }}
            QLineEdit#BrowserUrlBar:focus {{
                border: 1px solid {accent};
            }}
            QPushButton#BrowserDevToolsBtn {{
                background: transparent;
                color: {fg};
                border: 1px solid {border};
                border-radius: 6px;
                padding: 0 10px;
                font-size: 11px;
                font-weight: 600;
            }}
            QPushButton#BrowserDevToolsBtn:hover {{
                background: {hover};
            }}
            QPushButton#BrowserDevToolsBtn:checked {{
                background: {checked_bg};
                color: {accent};
                border: 1px solid {accent};
            }}
            QPushButton#BrowserPdfMark {{
                background: transparent;
                color: {muted};
                border: 1px dashed {border};
                border-radius: 14px;
                padding: 0 12px;
                font-size: 11px;
                font-weight: 600;
            }}
            QPushButton#BrowserPdfMark:hover {{
                background: {hover};
                color: {fg};
            }}
            QPushButton#BrowserPdfMark:checked {{
                background: {accent};
                color: {on_accent};
                border: 1px solid {accent};
            }}
            QTabWidget#BrowserTabs::pane {{
                border: none;
                background: {bg};
            }}
            QTabWidget#BrowserTabs QTabBar {{
                background: {bar_bg};
            }}
            QTabWidget#BrowserTabs QTabBar::tab {{
                background: {tab_bg};
                color: {muted};
                border: 1px solid {border};
                border-bottom: none;
                border-top-left-radius: 6px;
                border-top-right-radius: 6px;
                padding: 5px 10px;
                margin-right: 2px;
                margin-top: 3px;
                min-width: 72px;
                max-width: 170px;
                font-size: 11px;
            }}
            QTabWidget#BrowserTabs QTabBar::tab:selected {{
                background: {tab_sel};
                color: {fg};
                font-weight: 600;
            }}
            QTabWidget#BrowserTabs QTabBar::tab:hover:!selected {{
                background: {hover};
                color: {fg};
            }}
            QSplitter#BrowserSplitter::handle {{
                background: {border};
            }}
            QFrame#BrowserDevToolsPane {{
                background: {bg};
                border-top: 1px solid {border};
            }}
            QFrame#BrowserDevToolsHeader {{
                background: {bar_bg};
                border-bottom: 1px solid {border};
            }}
            QLabel#BrowserDevToolsTitle {{
                color: {muted};
                font-size: 11px;
                font-weight: 600;
            }}
            """
        )

    def cleanup(self) -> None:
        """Detach DevTools and release WebEngine pages cleanly before profile teardown."""
        self._detach_devtools()
        self.tabs.blockSignals(True)
        while self.tabs.count() > 0:
            w = self.tabs.widget(0)
            self.tabs.removeTab(0)
            if w is not None:
                w.setParent(None)
                w.deleteLater()
