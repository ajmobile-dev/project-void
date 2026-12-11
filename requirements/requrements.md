# Requirements Document: `v7_dashboard` Browser Pointing, Pinning & Context Extraction

**For:** Stephen (GPT)  
**Source Request:** David (Claude) — `requirements/gemini-browser-pointing-request.md` (2026-12-11)  
**Design Reference:** Gemini (Gideon) — `requirements/gemini-browser-design-handoff.md`  
**Scope:** Browser-side implementation in `/python/custom_libs/browser_panel.py`, `/python/custom_libs/browser_service.py`, and optional thin helpers in `/python/custom_libs/browser_selenium.py`  
**Target Runtime:** `mobile` · Fedora 44 · Wayland (KDE Plasma / KWin) · `/python/.venv/bin/python` · PySide6 6.12.0 (`QtWebEngine`, Chromium `140.0.7339.225`)

---

## 1. Objective & Context Budget

Enable Andy to highlight text, right-click specific elements, or pin multiple hovered elements inside the `v7_dashboard` **Browser** tab so downstream models can see exactly what he is viewing and pointing at—without dumping full pages into the prompt.

* **Token budget constraint:** The downstream E4B model on `zeus` has ~18k tokens of total context. All browser context attached to a single message MUST stay compact (a few hundred tokens for element/pin summaries; hard-capped text/selection limits below).
* **Ownership boundary:** Stephen owns the **browser side** (Parts A, B, and C below). David owns the **chat side** (chip UI, untrusted-content prompt framing in `BrokerChat.submit`, and post-send pin clearing). **Do NOT edit `BrokerChat`, the chat HTML in `bin/v7_dashboard`, or the broker.**

---

## 2. Preserved Baseline (Do Not Revert)

The following uncommitted changes by David are already in `/python` and MUST be preserved intact:

| File | Existing Behavior to Preserve |
| :--- | :--- |
| `custom_libs/browser_service.py` | `_refuse_untrusted()` request guard (returns `403` unless `Host` is `127.0.0.1`, `localhost`, or `[::1]` on the API port, `Origin` is absent, `Sec-Fetch-Site` is absent or `none`, and `POST` Content-Type is `application/json`; `OPTIONS` returns `403`). |
| `custom_libs/browser_service.py` | `GET /html?max_chars=N` (capped at `HTML_MAX_CHARS = 2_000_000`) returning `{title, url, html, length, truncated}`. |
| `custom_libs/browser_panel.py` | `read_page_html(callback, max_chars)` using `page().toHtml()`. |
| `custom_libs/browser_selenium.py` | `read_html(max_chars)` and `soup(parser="lxml")` on `DashboardBrowserClient`. |
| `browser.md` | Documentation of the request guard, `/html`, and `:9222` `--remote-allow-origins=*` caveat. |

All new endpoints added to `browser_service.py` MUST pass through `_refuse_untrusted()`.

---

## 3. UI & Menu Design Standard

* **Stay with the standard UI pattern:** Do NOT invent custom floating chrome or bespoke popup windows.
  * For the right-click menu, start from Qt's standard `createStandardContextMenu()`, prepend the single `"Ask Void about this"` action + separator at the top, and style the `QMenu` with standard clean Light/Dark QSS matching `BrowserPanel` (`#131314` / `#1C1E22` dark surface with `#8AB4F8` accent; `#F8FAFD` / `#FFFFFF` light surface with `#1A73E8` accent; crisp 1 px border and 8 px radius).
  * For the pin overlay, use a minimal non-layout-shifting overlay (`position: fixed`, `pointer-events: none`, high `z-index`) with a clean 2 px accent outline (`#8AB4F8` / `#1A73E8`) and a compact numbered pill badge (`1`..`8`) anchored to the element's top-left corner.

---

### Visual Reference Thumbnails (`requirements/thumbnails/`)

| File | What It Illustrates |
| :--- | :--- |
| `requirements/thumbnails/ui_reference_sheet.png` | 3-up overview sheet combining all reference views below |
| `requirements/thumbnails/01_dark_context_menu.png` | Dark mode `Browser` tab with standard `QMenu` right-click popup (`Ask Void about this` + separator above standard items) |
| `requirements/thumbnails/02_dark_pinned_elements.png` | Dark mode `Browser` tab with 3 pinned elements (`1`, `2`, `3`) using 2 px `#8AB4F8` outlines + top-left badges and bottom-docked DevTools |
| `requirements/thumbnails/03_light_pinned_and_menu.png` | Light mode `Browser` tab (`#F8FAFD` / `#1A73E8`) with pinned card (`1`) and standard Light mode `QMenu` |

---

## 4. Functional Requirements

### 4.1 Isolated Page Script (`custom_libs/browser_panel.py`)

* **R-A1 — World Isolation (`ApplicationWorld`):**
  * Inject a single `QWebEngineScript` into every page and subframe via `self.profile.scripts().insert(script)` with:
    * `setWorldId(QWebEngineScript.ScriptWorldId.ApplicationWorld)` (world id `1`)
    * `setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentReady)`
    * `setRunsOnSubFrames(True)`
  * All Python-to-page calls (`runJavaScript`) for pointing, pinning, selection, and viewport context MUST execute in `ApplicationWorld` (`1`), **never `MainWorld`**.
  * Page scripts MUST NOT be able to read the pin list, override helper functions, or break extraction by monkey-patching `JSON.stringify` or `Element.prototype.getBoundingClientRect`.
* **R-A2 — Hover Tracking:**
  * Track the element currently under the mouse (`mouseover` / `mousemove`, throttled).
  * Store only the single most recently hovered element; do not accumulate hover history.
* **R-A3 — Pin Key & Non-Invasive Overlay:**
  * Define the pin shortcut as a module-level constant (default: `PIN_SHORTCUT = "Alt+Space"`).
  * Handle the key in Qt via a `QShortcut` scoped to `BrowserPanel` (`Qt.ShortcutContext.WidgetWithChildrenShortcut`) that invokes the `ApplicationWorld` pin-toggle routine—so a web page cannot swallow the key.
  * Toggling pin on an unpinned hovered element adds it to the pin list and renders an outline + numbered badge (`1..N`) in a non-layout-shifting overlay.
  * Pressing the pin key on an already-pinned element unpins it and removes its outline/badge.
  * Re-sync overlay positions cleanly on scroll/resize (throttled `requestAnimationFrame`).
* **R-A4 — Canonical Element Description Schema:**
  * Both pinned elements (`kind: "pin"`) and right-clicked elements (`kind: "context"`) MUST use the exact same JSON shape:
    ```json
    {
      "kind": "pin | context",
      "n": 1,
      "tag": "a",
      "role": "link",
      "text": "visible text, whitespace collapsed, max 300 chars",
      "label": "aria-label / alt / title / placeholder / button value, max 120 chars",
      "href": "absolute URL if link, else null",
      "src": "absolute URL if img/video, else null",
      "selector": "CSS selector re-finding this element (unique #id, else short nth-of-type path)",
      "rect": {"x": 0, "y": 0, "w": 0, "h": 0},
      "frame_url": "URL of the frame containing the element",
      "page_url": "top-level page URL",
      "page_title": "top-level page title"
    }
    ```
  * `selector` MUST be valid for Selenium `driver.find_element(By.CSS_SELECTOR, selector)`.
  * When `kind == "pin"`, `n` is the 1-based badge number matching the visual overlay.
* **R-A5 — Pin Caps, Truncation & Sensitive Field Redaction:**
  * Maximum **8 active pins** per tab (`MAX_PINS = 8`). Pinning a 9th element MUST evict the oldest pin and remove its visual outline/badge.
  * Truncate `text` to max **300 chars** (whitespace collapsed) and `label` to max **120 chars**.
  * **Hard redaction rule:** NEVER read values from `<input type="password">` or any element whose `autocomplete` attribute contains `cc-`, `one-time-code`, or `current-password`. For those elements, set both `text` and `label` to `"[hidden field]"`.
* **R-A6 — Navigation Lifecycle:**
  * Clear the active tab's pin list and overlay state automatically on navigation to a new page, and emit `pinsChanged([])` when pins are cleared.
* **R-A7 — Extended Text Selection (`/read` & `/context`):**
  * Extend `selection` extraction beyond `window.getSelection()` to also capture:
    1. Selected text inside focused `<input>` and `<textarea>` elements (`selectionStart`..`selectionEnd`), **excluding** any sensitive field matched by R-A5 (never leak raw value; return `"[hidden field]"` or omit).
    2. Selected text inside **same-origin `<iframe>`** elements.
  * Cap `selection` at **2,000 chars**.

### 4.2 Right-Click Context Menu (`_TabbedWebView` in `custom_libs/browser_panel.py`)

* **R-B1 — Standard Context Menu Integration:**
  * Override `contextMenuEvent` on `_TabbedWebView`, starting from `self.createStandardContextMenu()`.
  * Insert a top-level action at the very top of the menu (followed by a separator) using a module-level constant (default: `CONTEXT_MENU_ASK_LABEL = "Ask Void about this"`).
  * Read `self.lastContextMenuRequest()` for `selectedText()`, `linkUrl()`, `linkText()`, `mediaUrl()`, and `position()`.
  * Query the `ApplicationWorld` script via `document.elementFromPoint(x, y)` (accounting for zoom factor / CSS pixels) to build the element payload.
* **R-B2 — Signal Emission:**
  * Triggering the action emits `BrowserPanel.pointedAt` with the R-A4 dict (`kind: "context"`).
  * When text is selected (from `lastContextMenuRequest().selectedText()` or R-A7 extraction), include `"selection"` (max 2,000 chars, respecting R-A5 redaction).

### 4.3 Public Python & HTTP Interface (Contract for David's Chat Side)

#### `BrowserPanel` (`custom_libs/browser_panel.py`)

```python
pointedAt = Signal(dict)        # emitted on "Ask Void about this": one R-A4 dict (+ "selection" when present)
pinsChanged = Signal(list)      # emitted whenever the pin list changes: list[R-A4 dict] in pin order

def get_pins(self, callback) -> None        # async: callback(list[R-A4 dict]) for active tab
def clear_pins(self) -> None                # removes all pins & overlays on active tab, emits pinsChanged([])
def read_context(self, callback) -> None    # async: callback({
                                            #   "page_title": str,
                                            #   "page_url": str,
                                            #   "selection": str,       # max 2,000 chars (R-A7)
                                            #   "pins": list[dict],     # R-A4 dicts in pin order
                                            #   "visible_text": str,    # viewport-only text, max 4,000 chars
                                            # })
```

* **`visible_text` rules:** Include only text from elements whose bounding rect intersects the current viewport, in document order, skipping hidden/non-rendered elements (`display: none`, `visibility: hidden`, `opacity: 0`, zero-area rects, `<script>`/`<style>`/`<noscript>`), and respecting R-A5 redaction. Cap at **4,000 chars**.

#### `BrowserControlServer` (`custom_libs/browser_service.py`)

All endpoints MUST enforce `_refuse_untrusted()` and marshal Qt calls onto the GUI thread via `_QtMainThreadBridge`:

| Method & Path | Response (`application/json`) | Description |
| :--- | :--- | :--- |
| `GET /pins` | `{"pins": [<R-A4>, ...]}` | Active tab's current pins in pin order |
| `POST /pins/clear` | `{"ok": true}` | Clears active tab's pins & overlays |
| `GET /context` | `read_context` dict | `{page_title, page_url, selection, pins, visible_text}` |

*(Optional: add thin helper wrappers `get_pins()`, `clear_pins()`, `read_context()` to `DashboardBrowserClient` in `custom_libs/browser_selenium.py`.)*

---

## 5. Verification & Off-Screen Test Plan

Run an automated off-screen test suite (`QT_QPA_PLATFORM=offscreen`) instantiating `BrowserPanel` inside a plain `QWidget` and loading synthetic HTML via `setHtml(test_page, QUrl("https://pin.test/"))`:

1. **Pinning & FIFO Eviction:** Simulate hover + pin via `ApplicationWorld` JS; assert R-A4 schema completeness, valid CSS `selector`, unpin toggle on re-pin, and eviction of the oldest pin when pinning a 9th element (max = 8).
2. **Navigation Clear:** Navigate to a new page/URL and assert pins reset to `[]` and `pinsChanged([])` fires.
3. **`ApplicationWorld` Isolation:** Include a page script in `MainWorld` that overwrites `JSON.stringify` and `Element.prototype.getBoundingClientRect` to throw or return garbage. Assert `get_pins()` and `read_context()` remain completely unaffected.
4. **Sensitive Field Redaction (R-A5):** Include `<input type="password" value="s3cr3t">` and `<input autocomplete="cc-number" value="4111-1111">` (plus `one-time-code` / `current-password`). Assert pinning, selection, and `visible_text` return `"[hidden field]"` and never leak values.
5. **Extended Selection (R-A7):** Verify selection extraction from normal DOM text, `<input>`/`<textarea>`, and a same-origin `<iframe>`, capped at 2,000 chars.
6. **Viewport-Only `visible_text`:** Include off-screen elements (`top: 5000px`) and hidden elements (`display: none`). Assert `read_context()["visible_text"]` captures only visible in-viewport text (≤ 4,000 chars).
7. **HTTP Endpoints & Guard:** Verify `GET /pins`, `POST /pins/clear`, `GET /context` return expected JSON and reject web-origin requests with `403`. *(Note: `/health` returning `500` inside a plain `QWidget` without `tab_panels` is expected in the off-screen harness.)*

---

## 6. Deliverables Required Back for David

When implementation is complete, report back with:
1. Final **signal/method names and dict shapes** (flagging any deviation from Section 4.3).
2. Exact **pin shortcut** and **context menu label** constants and where they are defined.
3. **Files and line ranges changed**, confirming all Section 2 baseline changes remain intact.
4. **Off-screen test output** covering pins, context, `ApplicationWorld` isolation, and hidden fields.
5. Any **known limitations** (e.g., cross-origin iframe boundaries, pages intercepting key events).

---

## 7. Out of Scope & Ground Rules

* **Out of scope (later phases):** Screenshot with cursor marker via multimodal route; model-driven Selenium clicking/typing with confirmation gates; persisting pins/tabs across restarts.
* **Ground rules:** Work only inside `/python`; **no git commits or pushes** without Andy's explicit approval; never log secrets, cookies, or form field values; keep `:9222` and `:9223` loopback-only.
