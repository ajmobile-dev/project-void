"""Embedded tabbed Chromium browser panel with toggleable DevTools and AI screen-reading hooks.

Designed as a drop-in drawer panel for bin/v7_dashboard (PySide6 + QtWebEngine).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.parse import quote_plus

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QColor, QKeySequence, QPixmap, QShortcut
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineScript, QWebEngineSettings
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


PIN_SHORTCUT = "Alt+Space"
CONTEXT_MENU_ASK_LABEL = "Ask Void about this"
MAX_PINS = 8
WORLD = QWebEngineScript.ScriptWorldId.ApplicationWorld.value

# Installed once per profile. Only the DOM is shared with the site's scripts.
_PAGE_SCRIPT = r"""
(() => {
  const sensitive = 'input[type=password i],[autocomplete*="cc-" i],' +
                    '[autocomplete*="one-time-code" i],[autocomplete*="current-password" i]';
  const hidden = '[hidden field]';
  const clean = (s, n) => (typeof s === 'string' ? s : '').replace(/\s+/g, ' ').trim().slice(0, n);
  function privateField(el) {
    for (; el; el = el.getRootNode().host) if (el.closest(sensitive)) return true;
    return false;
  }

  function selection(doc = document) {
    let el = doc.activeElement;
    while (el?.shadowRoot?.activeElement) el = el.shadowRoot.activeElement;
    if (el?.localName === 'iframe') return el.contentDocument ? selection(el.contentDocument) : '';
    if (privateField(el)) return '';
    if (el?.matches('input,textarea') && el.selectionStart != null)
      return el.value.slice(el.selectionStart, Math.min(el.selectionEnd, el.selectionStart + 2000));
    const sel = doc.getSelection();
    if (!sel?.rangeCount || sel.isCollapsed) return '';
    const range = sel.getRangeAt(0);
    const root = range.commonAncestorContainer;
    if (privateField(root.nodeType === 1 ? root : root.parentElement)) return '';
    for (const field of root.querySelectorAll?.(sensitive) || [])
      if (range.intersectsNode(field)) return '';
    return sel.toString().slice(0, 2000);
  }

  function textNodes(root, limit, viewport) {
    if (!root) return '';
    const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    const range = document.createRange();
    let out = '';
    for (let node; out.length < limit && (node = walk.nextNode());) {
      const el = node.parentElement;
      if (!el || !node.data.trim() || privateField(el) ||
          el.closest('script,style,noscript,textarea,select') ||
          !el.checkVisibility({opacityProperty:true, visibilityProperty:true})) continue;
      if (viewport) {
        range.selectNodeContents(node);
        if (![...range.getClientRects()].some(r => r.width && r.height &&
            r.right > 0 && r.bottom > 0 && r.left < innerWidth && r.top < innerHeight)) continue;
      }
      out += (out ? ' ' : '') + clean(node.data, limit - out.length);
    }
    return out.slice(0, limit);
  }

  function hit(x, y) {
    let el = document.elementFromPoint(x, y);
    while (el?.shadowRoot) {
      const next = el.shadowRoot.elementFromPoint(x, y);
      if (!next || next === el) break;
      el = next;
    }
    return el;
  }
  function selector(el) {
    const root = el.getRootNode(), parts = [];
    for (; el; el = el.parentElement) {
      const id = '#' + CSS.escape(el.id);
      if (el.id && root.querySelectorAll(id).length === 1) {
        parts.unshift(id);
        break;
      }
      let n = 1;
      for (let p = el.previousElementSibling; p; p = p.previousElementSibling)
        if (p.localName === el.localName) n++;
      parts.unshift(CSS.escape(el.localName) + ':nth-of-type(' + n + ')');
    }
    return parts.join(' > ');
  }
  function describe(el, kind, n) {
    const path = [];
    for (let node = el; node; node = node.getRootNode().host) path.unshift(selector(node));
    const tag = el.localName, r = el.getBoundingClientRect(), redact = privateField(el);
    const link = el.closest('a[href]')?.href;
    const source = el.currentSrc || el.src;
    const role = el.getAttribute('role') || ({a:'link',button:'button',img:'img',
      textarea:'textbox',select:'combobox',input:'textbox'})[tag] || '';
    const label = redact ? hidden : clean(el.getAttribute('aria-label') || el.getAttribute('alt') ||
      el.getAttribute('title') || el.getAttribute('placeholder') ||
      (el.matches('input[type=button],input[type=submit],input[type=reset],button') ? el.value : ''), 120);
    return {kind, n, tag, role, label, text:redact ? hidden : textNodes(el, 300, false),
      href:typeof link === 'string' ? link : null, src:typeof source === 'string' ? source : null,
      selector:path[0], in_shadow:path.length > 1, shadow_path:path.length > 1 ? path : [],
      rect:{x:r.x,y:r.y,w:r.width,h:r.height}, frame_url:location.href,
      page_url:location.href, page_title:document.title};
  }

  let hover = null, moveFrame = 0, paintFrame = 0, seq = 0, color, pins = [];
  function move(e) {
    cancelAnimationFrame(moveFrame);
    moveFrame = requestAnimationFrame(() => { hover = hit(e.clientX, e.clientY); });
  }
  document.addEventListener('mousemove', move, true);
  document.addEventListener('mouseover', move, true);
  document.addEventListener('mouseleave', () => { cancelAnimationFrame(moveFrame); hover = null; });
  function paint() {
    paintFrame = 0;
    pins.forEach(({el, box, pill}, i) => {
      const r = el.getBoundingClientRect();
      box.style.cssText = 'all:initial;position:fixed;pointer-events:none;z-index:2147483647;' +
        'outline:2px solid ' + color + ';left:' + r.x + 'px;top:' + r.y + 'px;width:' +
        r.width + 'px;height:' + r.height + 'px;display:' + (r.width && r.height ? 'block' : 'none');
      pill.style.cssText = 'position:absolute;left:0;top:0;font:bold 12px sans-serif;padding:2px 5px;' +
        'border-radius:8px;background:' + color + ';color:' + (color === '#8AB4F8' ? '#111' : 'white');
      pill.textContent = i + 1;
    });
  }
  function schedule() {
    if (pins.length && !paintFrame) paintFrame = requestAnimationFrame(paint);
  }
  addEventListener('scroll', schedule, true);
  addEventListener('resize', schedule);
  function remove(predicate) {
    pins = pins.filter(p => {
      if (!predicate(p)) return true;
      p.box.remove();
      return false;
    });
  }
  function list() {
    remove(p => !p.el.isConnected);
    paint();
    return pins.map(({el,id}, i) => ({...describe(el, 'pin', i+1), pin_id:id}));
  }
  globalThis.voidBrowser = {
    selection,
    length: () => selection().length,
    list,
    theme(c) { color = c; paint(); return true; },
    toggle(c) {
      color = c;
      if (!hover?.isConnected) return list();
      if (pins.some(p => p.el === hover)) remove(p => p.el === hover);
      else {
        remove(p => !p.el.isConnected);
        if (pins.length >= __MAX_PINS__) remove(p => p === pins[0]);
        const box = document.createElement('div'), pill = document.createElement('span');
        box.setAttribute('aria-hidden','true');
        box.attachShadow({mode:'closed'}).append(pill);
        document.documentElement.append(box);
        pins.push({el:hover, box, pill, id:++seq});
      }
      return list();
    },
    clear(ids) { remove(p => !ids || ids.includes(p.id)); return list(); },
    point(x,y) {
      const el = hit(x,y);
      if (!el) return null;
      const item = describe(el, 'context', 1), selected = selection();
      if (selected && !privateField(el)) item.selection = selected;
      return item;
    },
    context() {
      return {page_title:document.title, page_url:location.href, selection:selection(), pins:list(),
        visible_text:textNodes(document.body, 4000, true), viewport:{w:innerWidth,h:innerHeight}};
    }
  };
})();
""".replace("__MAX_PINS__", str(MAX_PINS))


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
        self.doc_id = 0
        page = _BrowserWebPage(profile, self)
        self.setPage(page)
        s = self.settings()
        s.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, True)
        s.setAttribute(QWebEngineSettings.WebAttribute.LocalStorageEnabled, True)
        s.setAttribute(QWebEngineSettings.WebAttribute.PluginsEnabled, True)
        s.setAttribute(QWebEngineSettings.WebAttribute.FullScreenSupportEnabled, False)
        s.setAttribute(QWebEngineSettings.WebAttribute.ScrollAnimatorEnabled, True)

    def contextMenuEvent(self, event):
        request = self.lastContextMenuRequest()
        if request is None:
            return super().contextMenuEvent(event)
        # Copy coordinates while the request is valid. Read selection only through
        # the isolated helper, since Qt's raw selectedText bypasses redaction.
        pos, zoom, doc = request.position(), self.zoomFactor(), self.doc_id
        menu = self.createStandardContextMenu()
        first = next(iter(menu.actions()), None)
        ask = QAction(CONTEXT_MENU_ASK_LABEL, menu)
        menu.insertAction(first, ask)
        menu.insertSeparator(first)
        dark = self._browser._dark_theme
        bg, fg = ("#1C1E22", "#E8EAED") if dark else ("#FFFFFF", "#202124")
        menu.setStyleSheet(
            f"QMenu {{background:{bg}; color:{fg}; border:1px solid #80868B; border-radius:8px;}}"
            "QMenu::item {padding:6px 14px;}"
            f"QMenu::item:selected {{background:{self._browser._accent()}; color:{bg};}}")
        chosen = menu.exec(event.globalPos())
        menu.deleteLater()
        if chosen is ask and self.doc_id == doc and self is self._browser.current_view():
            self._browser._point(self, pos.x() / zoom, pos.y() / zoom)

    def createWindow(self, window_type: QWebEnginePage.WebWindowType) -> QWebEngineView:
        return self._browser.add_tab()


class BrowserPanel(QWidget):
    """Self-contained multi-tab Chromium browser with toggleable DevTools and AI read hooks."""

    pointedAt = Signal(dict)
    pinsChanged = Signal(list)
    selectionChanged = Signal(dict)
    documentChanged = Signal(int)
    urlChanged = Signal(str)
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
        script = QWebEngineScript()
        script.setWorldId(WORLD)
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentReady)
        script.setRunsOnSubFrames(True)
        script.setSourceCode(_PAGE_SCRIPT)
        self.profile.scripts().insert(script)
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

        for btn in (self.back_btn, self.fwd_btn, self.reload_btn, self.home_btn):
            btn.setObjectName("BrowserNavBtn")
            nav_layout.addWidget(btn)
        nav_layout.addWidget(self.url_bar, 1)
        nav_layout.addWidget(self.devtools_btn)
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
        self.dock_toggle_btn.clicked.connect(self._toggle_devtools_dock)
        self.devtools_close_btn.clicked.connect(lambda: self.devtools_btn.setChecked(False))
        self.tabs.tabCloseRequested.connect(self._close_tab)
        self.tabs.currentChanged.connect(self._on_tab_changed)

        # Scoped keyboard shortcuts (only active when focus is inside the browser drawer)
        for seq, fn in (
            (PIN_SHORTCUT, self._toggle_pin),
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
        # Coalesce native notifications without copying selected text into Python.
        timer = view.selection_timer = QTimer(view)
        timer.setSingleShot(True)
        timer.setTimerType(Qt.TimerType.PreciseTimer)
        timer.setInterval(250)
        timer.timeout.connect(lambda: self._selection_note(view))
        view.page().selectionChanged.connect(lambda: None if timer.isActive() else timer.start())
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
        if isinstance(widget, _TabbedWebView) and widget.page() is self._inspected_page:
            self._detach_devtools()
        self.documentChanged.emit(widget.tab_id)
        widget.selection_timer.stop()
        self.tabs.removeTab(index)
        if widget is not None:
            widget.deleteLater()

    def _on_tab_changed(self, index: int) -> None:
        view = self.tabs.widget(index)
        if not isinstance(view, _TabbedWebView):
            return
        self._script(view, "theme", [self._accent()], lambda _: None)
        self._script(view, "list", [], lambda pins: self._publish_pins(view, pins))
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
        if loading:
            view.doc_id += 1
            view.selection_timer.stop()
            self.documentChanged.emit(view.tab_id)
            self._publish_pins(view, [])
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

    def page_map(self, callback, tab_id=None):
        from browser_axtree import Request
        Request(self, tab_id, callback)

    def run_action(self, action, callback):
        from browser_axtree import Request
        Request(self, action.get("tab_id"), callback, dict(action))

    def tab_view(self, tab_id=None):
        if tab_id is None:
            return self.current_view()
        return next((v for v in (self.tabs.widget(i) for i in range(self.tabs.count()))
                     if v.tab_id == tab_id), None)

    def _script(self, view, method, args, callback):
        if view is None or self.tab_view(view.tab_id) is not view:
            callback(None)
            return
        tab, doc = view.tab_id, view.doc_id
        js = f"JSON.stringify(globalThis.voidBrowser?.{method}(...{json.dumps(args)}))"

        def done(raw):
            if not isinstance(raw, str) or self.tab_view(tab) is not view or view.doc_id != doc:
                callback(None)
                return
            try:
                result = json.loads(raw)
            except ValueError:
                callback(None)
                return
            if isinstance(result, dict):
                result.update(tab_id=tab, doc_id=doc)
            pins = result.get("pins", []) if isinstance(result, dict) else result
            if isinstance(pins, list):
                for pin in pins:
                    pin.update(tab_id=tab, doc_id=doc)
            callback(result)

        view.page().runJavaScript(js, WORLD, done)

    def _selection_note(self, view):
        def report(length):
            if length is not None and view is self.current_view():
                self.selectionChanged.emit({"tab_id": view.tab_id, "length": length})
        self._script(view, "length", [], report)

    def _point(self, view, x, y):
        def publish(item):
            if item and view is self.current_view():
                self.pointedAt.emit(item)
        self._script(view, "point", [x, y], publish)

    def _accent(self):
        return "#8AB4F8" if self._dark_theme else "#1A73E8"

    def _publish_pins(self, view, pins):
        if pins is not None and view is self.current_view():
            self.pinsChanged.emit(pins)

    def _toggle_pin(self):
        view = self.current_view()
        self._script(view, "toggle", [self._accent()], lambda pins: self._publish_pins(view, pins))

    def get_pins(self, callback, tab_id=None):
        self._script(self.tab_view(tab_id), "list", [], lambda pins: callback(pins or []))

    def clear_pins(self, tab_id=None, *, ids=None, callback=None):
        view = self.tab_view(tab_id)

        def cleared(pins):
            self._publish_pins(view, pins)
            if callback:
                callback(pins is not None)
        self._script(view, "clear", [ids], cleared)

    def read_context(self, callback, tab_id=None):
        def received(data):
            if data:
                chars = len(json.dumps(data, ensure_ascii=False))
                data["approx_tokens"] = (chars + 3) // 4
            callback(data or {})
        self._script(self.tab_view(tab_id), "context", [], received)

    def read_page_text(self, callback) -> None:
        """Asynchronously extract structured visible DOM text from the active tab."""
        view = self.current_view()
        if view is None:
            callback({"title": "", "url": "", "text": "", "selection": "", "links": []})
            return
        js = """
        (() => {
            const links = Array.from(document.querySelectorAll('a[href]'))
                .slice(0, 60)
                .map(a => ({ text: (a.innerText || '').trim().slice(0, 80), href: a.href }))
                .filter(l => l.text);
            return JSON.stringify({
                title: document.title || '',
                url: location.href || '',
                selection: globalThis.voidBrowser?.selection() || '',
                text: (document.body && document.body.innerText) ? document.body.innerText.slice(0, 32000) : '',
                links
            });
        })();
        """
        def _on_res(raw):
            if isinstance(raw, str):
                try:
                    callback(json.loads(raw))
                    return
                except ValueError:
                    pass
            callback(raw if isinstance(raw, dict) else {"title": view.title(), "url": view.url().toString(), "text": "", "selection": "", "links": []})

        view.page().runJavaScript(js, WORLD, _on_res)

    def read_page_html(self, callback, max_chars: int = 2_000_000) -> None:
        """Asynchronously return the active tab's current DOM as HTML (for BeautifulSoup/lxml).

        Uses QWebEnginePage.toHtml, which serializes the live DOM from Chromium, so
        content added by page scripts after load is included.
        """
        view = self.current_view()
        if view is None:
            callback({"title": "", "url": "", "html": "", "length": 0, "truncated": False})
            return
        title, url = view.title(), view.url().toString()

        def _on_html(html):
            html = html if isinstance(html, str) else ""
            callback({"title": title, "url": url, "html": html[:max_chars],
                      "length": len(html), "truncated": len(html) > max_chars})

        view.page().toHtml(_on_html)

    def capture_viewport(self) -> QPixmap | None:
        """Capture a QPixmap snapshot of the currently active browser tab."""
        view = self.current_view()
        return view.grab() if view is not None else None

    # --------------------------------------------------------------- theme

    def set_dark_theme(self, dark: bool) -> None:
        self._dark_theme = bool(dark)
        for i in range(self.tabs.count()):
            self._script(self.tabs.widget(i), "theme", [self._accent()], lambda _: None)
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
