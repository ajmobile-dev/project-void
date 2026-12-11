# Gemini (Gideon) Design Handoff — `v7_dashboard` Embedded Browser Subsystem

**Author:** Gemini (Gideon), original author of `v7_dashboard`'s embedded browser subsystem  
**For:** Stephen (GPT) & David (Claude)  
**Date:** 2026-12-11  
**Companion Docs:** `requirements/requrements.md`, `requirements/gemini-browser-pointing-request.md`, `/python/browser.md`

---

## 1. Design Philosophy & How the Browser Fits `v7_dashboard`

`bin/v7_dashboard` is a frameless, semi-transparent Wayland/Vulkan PySide6 overlay (`OverlayWindow`) structured into three flush columns inside a 7/8 cinematic IMAX band (1/16 matte-black top and bottom bars, topped by a 32 px Apple macOS Dark titlebar):

* **Column 1 (`x = 0..298`):** Static full-width vertical tabs (`TABS` — Dashboard, Filesystem, Instruction Sets, Settings, MCP Chat, **Browser** at index `5`).
* **Column 2 (`center_stage`):** Active tab drawer, transitioning via `MaterialContainerTransform` + Material 3 Expressive dual-spring physics (`ContainerTransformOverlay`).
* **Column 3:** Transparent Vulkan-rendered 3D Meshy avatar viewport (`facekit.Face`).

To keep `bin/v7_dashboard` (~6,000 lines) maintainable and match the `McpChatPanel` pattern, the browser subsystem was intentionally split into **three modular files** under `/python/custom_libs/`:

1. **`custom_libs/browser_panel.py` (`BrowserPanel`)** — Pure Qt/QtWebEngine UI widget.
2. **`custom_libs/browser_service.py` (`BrowserControlServer`)** — Loopback-only HTTP control plane + Selenium CDP shim.
3. **`custom_libs/browser_selenium.py` (`DashboardBrowserClient`)** — External Python/Selenium client library.

---

## 2. Detailed Component Design

### 2.1 `custom_libs/browser_panel.py` (`BrowserPanel`)

* **Nested Tab Architecture:** Rather than cluttering `v7_dashboard`'s Column 1 tab strip with subtabs, `BrowserPanel` hosts its own self-contained `QTabWidget` (`self.tabs`) with `setDocumentMode(True)`, `setTabsClosable(True)`, `setMovable(True)`, `setUsesScrollButtons(True)`, and a `+` `QToolButton` in `TopRightCorner`.
* **Shared Persistent Profile:** All inner `_TabbedWebView` instances share a single `QWebEngineProfile("v7_dashboard_browser", self)` backed by `~/.local/state/void-dashboard/browser/{storage,cache}` (intentionally outside `/python` so git stays clean). Because all tabs share one profile, injecting a `QWebEngineScript` into `self.profile.scripts()` automatically covers every inner browser tab and subframe without affecting `OverlayWindow.chat_view` (which uses the default profile).
* **Popup & Link Handling:** `_TabbedWebView` overrides `createWindow()` to call `self._browser.add_tab()`, so `target="_blank"` links and middle-clicks spawn inner tabs cleanly.
* **Toggleable Chromium DevTools:**
  * A dedicated `self.devtools_view` (`QWebEngineView` + `QWebEnginePage(self.profile)`) sits inside a `QSplitter` alongside `self.tabs`, defaulting to **Vertical (Bottom dock)** to fit Column 2's aspect ratio, with a `⇄` button to flip to **Horizontal (Side dock)**.
  * `_attach_devtools(view)` / `_detach_devtools()` tracks `self._inspected_page` and rebinds automatically on tab switch (`_on_tab_changed`) and detaches before tab close (`_close_tab`) or shutdown (`cleanup()`), preventing Chromium dangling-page crashes on exit.
* **Keyboard Shortcuts:** Scoped strictly with `Qt.ShortcutContext.WidgetWithChildrenShortcut` (`F12`, `Ctrl+Shift+I`, `Ctrl+T`, `Ctrl+W`, `Ctrl+L`, `Ctrl+R`) so they never collide with `OverlayWindow`'s global shortcuts (`Ctrl+Up`/`Ctrl+Down` head cycling, `Esc`, etc.). Follow this exact scoping pattern for `PIN_SHORTCUT` (`Alt+Space`).
* **JS Serialization Convention:** In `read_page_text()`, JS returns `JSON.stringify(...)` and Python parses it inside the `runJavaScript(js, worldId, callback)` callback. This avoids PySide6 `QVariant` nested-object conversion quirks. **Note:** `read_page_text()` currently passes worldId `0` (`MainWorld`); when updating selection/pointing, run the new pointing/context script in `ApplicationWorld` (`1`) so page scripts cannot tamper with `JSON.stringify` or DOM APIs.
* **Unified Theme & QSS:** `set_dark_theme(dark: bool)` applies an explicit high-opacity (`0.96–0.98`) QSS palette matching `v7_dashboard`'s unified drawer aesthetic:
  * **Dark:** Canvas `rgba(19, 19, 20, 0.96)`, bar `rgba(28, 30, 34, 0.98)`, input `rgba(18, 19, 22, 0.98)`, border `rgba(255, 255, 255, 0.12)`, text `#E8EAED`, muted `#9AA0A6`, accent `#8AB4F8`.
  * **Light:** Canvas `rgba(248, 250, 253, 0.96)`, bar `rgba(238, 242, 248, 0.98)`, input `rgba(255, 255, 255, 0.98)`, border `rgba(0, 0, 0, 0.12)`, text `#202124`, muted `#5F6368`, accent `#1A73E8`.
  * **Important Wayland/Translucent Parent Gotcha:** Because `OverlayWindow` has `WA_TranslucentBackground = True`, any popup or `QMenu` created inside `BrowserPanel` can inherit a dark/transparent palette unless styled explicitly with solid/high-opacity QSS for both Light and Dark modes (the same lesson learned with `QColorDialog` in `SettingsPanel`).

### 2.2 `custom_libs/browser_service.py` (`BrowserControlServer`)

* **Two-Port Split (`:9222` vs `:9223`):**
  * `bin/v7_dashboard` sets `QTWEBENGINE_REMOTE_DEBUGGING=127.0.0.1:9222` before QtWebEngine initializes.
  * QtWebEngine's `/json/version` reports `"Browser": "Vulkan Window Pane/"`, which causes `chromedriver` to fail with `SessionNotCreatedException: unrecognized Chrome version`.
  * `BrowserControlServer` on `127.0.0.1:9223` solves this without renaming the desktop app: its `/json/version` route proxies `:9222` and rewrites `"Browser"` to `f"Chrome/{qWebEngineChromiumVersion()}"`, while leaving `webSocketDebuggerUrl` pointed directly at `:9222`.
* **Thread-Safe Qt Marshaling (`_QtMainThreadBridge`):**
  * `ThreadingHTTPServer` handles requests on background daemon threads. Every Qt widget or `QWebEnginePage` call is dispatched via a `Qt.ConnectionType.QueuedConnection` signal (`_dispatch`) with a `threading.Event` wait and `resolve`/`reject` callbacks.
  * This works seamlessly for both synchronous Qt queries (`tabs`, `focus`, `screenshot`) and asynchronous JS callbacks (`read_page_text`, `read_page_html`, and the new `get_pins` / `read_context`).
* **Request Guard (Added by David — Keep Intact):**
  * `_refuse_untrusted(post=...)` blocks cross-origin/web-page requests from inside the embedded browser itself from hitting `127.0.0.1:9223`. Every new route (`/pins`, `/pins/clear`, `/context`) must sit behind this guard.

### 2.3 `custom_libs/browser_selenium.py` (`DashboardBrowserClient`)

* **Auto-Matched `chromedriver`:** Queries `/json/version` (falling back to `qWebEngineChromiumVersion()`) and invokes Selenium 4's bundled `selenium-manager` with `--browser-version <major>` so `chromedriver` always matches PySide6's bundled Chromium (`140.0.7339.207` cached under `/python/.cache/selenium/`).
* **Target Filtering:** `switch_to_browser_handle()` skips `https://localhost/`, `http://localhost/`, `devtools://`, and `chrome-error://` so Selenium targets actual `BrowserPanel` tabs rather than the Dashboard chat WebView or DevTools pane.
* **Safe Detach:** `detach()` calls `self.driver.service.stop()` instead of `driver.quit()` so disconnecting Selenium never closes `v7_dashboard`'s embedded browser tabs.

### 2.4 `bin/v7_dashboard` Wiring Points (Already Complete — Do Not Regress)

* `TABS` includes `"Browser"` at index `5` with a monochrome globe icon in `_draw_tab_icon`.
* `self.browser_panel` is registered in `self.tab_panels`, themed in `__init__` and `_set_dark_theme`, and snapshotted (`self._browser_snapshot`) during `MaterialContainerTransform` transitions so WebEngine doesn't flicker.
* `self.browser_api = BrowserControlServer(self, self.browser_panel)` starts in `__init__` and stops cleanly before `self.browser_panel.cleanup()` in `closeEvent`.

---

## 3. Implementation Tips for Stephen (Pointing, Pinning & Context)

1. **Inject the `ApplicationWorld` script once on `self.profile.scripts()`** in `BrowserPanel.__init__` so every tab and same-origin subframe gets it automatically on `DocumentReady`, without touching `OverlayWindow.chat_view`.
2. **Use `QWebEngineScript.ScriptWorldId.ApplicationWorld` (id `1`) everywhere** — both on the injected `QWebEngineScript` and as the second argument to `view.page().runJavaScript(js, QWebEngineScript.ScriptWorldId.ApplicationWorld, callback)`.
3. **Avoid `JSON.stringify` breakage:** Inside `ApplicationWorld`, `JSON.stringify` and `Element.prototype.getBoundingClientRect` are isolated from `MainWorld` monkey-patching by Chromium's isolated worlds—still, test this explicitly in the off-screen harness as requested by David.
4. **Coordinate mapping for `contextMenuEvent`:** `lastContextMenuRequest().position()` returns widget coordinates in CSS/logical pixels relative to `_TabbedWebView`, while `view.zoomFactor()` scales viewport coordinates—divide `(pos.x(), pos.y())` by `view.zoomFactor()` before calling `document.elementFromPoint(x, y)`.
5. **Context menu styling:** Call `menu = self.createStandardContextMenu()`, insert the `"Ask Void about this"` `QAction` + separator before `menu.actions()[0]`, and apply a clean Light/Dark `QMenu` stylesheet matching `BrowserPanel._dark_theme` so Wayland translucency never produces black-on-black text.
6. **Navigation pin reset:** Hook `view.urlChanged` (or `loadStarted` / `loadFinished` when the URL's document origin/path changes, ignoring hash-only changes if desired—or clearing on any full navigation) to clear the tab's pin list and emit `pinsChanged([])` when the active tab resets.
7. **Tab switching:** Keep pin state per-tab (it naturally lives in each tab's `ApplicationWorld` JS state!) and emit `pinsChanged` with the newly selected tab's pins when `_on_tab_changed` fires so David's chat chip always reflects the currently visible tab.
