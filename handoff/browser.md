# `v7_dashboard` Embedded Browser, DevTools & Selenium Control Guide

Complete architecture, task reference, API specification, and usage manual for the embedded Chromium browser tab, toggleable DevTools inspector, local HTTP control webservice, and Selenium automation hook in `/python/bin/v7_dashboard`.

---

## 1. Overview & Architecture

`bin/v7_dashboard` embeds a full multi-tab Chromium browser (`PySide6 6.12.0` / `QtWebEngine`, Chromium `140.0.7339.225`) directly inside the **Browser** tab of Column 2, alongside a loopback-only control plane for AI screen reading and Selenium WebDriver automation.

```text
┌──────────────────────────────────────────────────────────────────────────┐
│ bin/v7_dashboard (PySide6 / Wayland / Vulkan OverlayWindow)              │
│                                                                          │
│  Column 1 (Tabs)       Column 2 (Active Drawer)        Column 3 (3D)     │
│  • Dashboard           ┌────────────────────────────┐  Vulkan Meshy      │
│  • Filesystem          │ BrowserPanel (Tab 5)       │  Avatar Viewport   │
│  • Instruction Sets    │  ├─ Nav Bar + DevTools Btn │                    │
│  • Settings            │  ├─ Inner QTabWidget (+)   │                    │
│  • MCP Chat            │  └─ Toggleable DevTools    │                    │
│  • Browser  ──────────►└────────────┬───────────────┘                    │
│                                     │                                    │
│  Background Services (127.0.0.1 only)                                    │
│  ├─ QtWebEngine CDP :9222  (raw Chromium DevTools Protocol)              │
│  └─ BrowserControlServer :9223                                           │
│       ├─ Qt GUI-thread HTTP API (/health, /tabs, /read, /screenshot, …)  │
│       └─ Selenium-compatible CDP shim (/json/version, /json/*)           │
└──────────────────────────────────────────────────────────────────────────┘
                                      ▲
                                      │
          ┌───────────────────────────┴───────────────────────────┐
          │ External Scripts / AI Agents / MCP Tools              │
          │  • custom_libs/browser_selenium.py                    │
          │    (DashboardBrowserClient: Selenium + HTTP API)      │
          │  • Direct HTTP/curl -> 127.0.0.1:9223/*               │
          │  • Direct Selenium  -> debuggerAddress=127.0.0.1:9223 │
          └───────────────────────────────────────────────────────┘
```

### Why There Are Two Local Ports (`9222` and `9223`)
* **`127.0.0.1:9222` (Raw QtWebEngine CDP):** Native Chromium remote-debugging endpoint enabled via `QTWEBENGINE_REMOTE_DEBUGGING=127.0.0.1:9222`. QtWebEngine advertises `"Browser": "Vulkan Window Pane/"` on `/json/version`, which `chromedriver` rejects as an unrecognized Chrome version.
* **`127.0.0.1:9223` (`BrowserControlServer`):**
  1. **Selenium CDP Shim:** Proxies `/json/version` and `/json/*` to `:9222` while rewriting `"Browser"` to `"Chrome/140.0.7339.225"` (keeping `webSocketDebuggerUrl` pointed directly at the `:9222` DevTools WebSocket). Point Selenium's `debuggerAddress` at **`127.0.0.1:9223`**.
  2. **Qt-Level Control & AI Read API:** Exposes thread-safe HTTP endpoints marshaled onto the Qt GUI thread for actions Selenium/CDP cannot perform on its own (switching `v7_dashboard` to the **Browser** tab, creating/selecting/closing inner `BrowserPanel` tabs, toggling DevTools, reading structured DOM text, and grabbing viewport PNGs).

---

## 2. File Map

| Path | Role |
| :--- | :--- |
| `/python/bin/v7_dashboard` | Registers `"Browser"` in `TABS` (index `5`, globe icon), mounts `BrowserPanel` in `self.tab_panels`, syncs Light/Dark theme and `MaterialContainerTransform` snapshots, enables `QTWEBENGINE_REMOTE_DEBUGGING=127.0.0.1:9222`, and starts/stops `BrowserControlServer`. |
| `/python/custom_libs/browser_panel.py` | `BrowserPanel` widget: multi-tab `QWebEngineView` (`_TabbedWebView`), persistent `QWebEngineProfile`, navigation bar, toggleable Chromium DevTools pane with bottom/side dock toggle, unified Light/Dark QSS, and AI hooks (`read_page_text`, `capture_viewport`). |
| `/python/custom_libs/browser_service.py` | `BrowserControlServer`: loopback-only `ThreadingHTTPServer` (`127.0.0.1:9223`) with a Qt main-thread signal bridge (`_QtMainThreadBridge`), JSON/PNG endpoints, and the Selenium `/json/version` shim. |
| `/python/custom_libs/browser_selenium.py` | `DashboardBrowserClient` & `resolve_chromedriver()`: Python client that auto-resolves matching `chromedriver 140` via `selenium-manager`, attaches Selenium to `127.0.0.1:9223`, filters out Dashboard chat (`localhost`) and `devtools://` handles, wraps the HTTP API, and detaches cleanly without killing `v7_dashboard`. |
| `/python/void-chrome-cache/` | Persistent Chromium storage & cache directory (`storage/` = cookies and logins, `cache/`) shared across all inner browser tabs and restarts. Moved here 12-11 on Andy's word (was `~/.local/state/void-dashboard/browser/`, and `~` is `/python` on mobile). Kept out of git by `.git/info/exclude`; mode 700. Treat `storage/` like a credentials folder. |

---

## 3. Interactive UI Features & Shortcuts

### Browser Tab Controls
* **Independent Inner Tabs:** Selecting **Browser** in Column 1 opens a self-contained browser with its own closable, movable, scrollable tab strip (`+` button in the top-right corner). Links with `target="_blank"` automatically open in a new inner tab via `createWindow()`.
* **Shared Persistent Session:** All inner tabs share one `QWebEngineProfile` (`v7_dashboard_browser`) with persistent cookies and local storage.
* **Omnibox (`URL / Search`):** Accepts full URLs (`https://...`, `http://...`, `file://...`, `about:`, `chrome://`), bare hostnames (`example.com`, `localhost:8000` -> auto-prefixed with `https://`), or search terms (routed to Google Search).
* **Developer Tools (`DevTools`):**
  * Click **DevTools** in the nav bar (or press `F12` / `Ctrl+Shift+I`) to open/close Chromium DevTools.
  * Automatically re-attaches when switching between inner browser tabs.
  * Defaults to a bottom split dock; click **`⇄`** in the DevTools header bar to toggle between **Bottom** and **Side** dock.
* **Theme Sync:** Follows `v7_dashboard`'s global Light/Dark mode (`set_dark_theme(dark)`).

### Keyboard Shortcuts (Scoped to Browser Panel)

| Shortcut | Action |
| :--- | :--- |
| `F12` or `Ctrl+Shift+I` | Toggle Chromium DevTools pane |
| `Ctrl+T` | Open a new inner browser tab |
| `Ctrl+W` | Close the current inner tab (resets to Home if it is the last tab) |
| `Ctrl+L` | Focus and select the URL / search bar |
| `Ctrl+R` | Reload the active tab |

---

## 4. Environment Variables

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `V7_BROWSER_HOME` | `https://www.google.com` | Default homepage for new browser tabs and the Home (`⌂`) button |
| `QTWEBENGINE_REMOTE_DEBUGGING` | `127.0.0.1:9222` | Raw QtWebEngine CDP host:port |
| `V7_BROWSER_API_PORT` | `9223` | Port for `BrowserControlServer` (`127.0.0.1` only; set `0` to disable) |
| `V7_SELENIUM_DEBUGGER_ADDR` | `127.0.0.1:9223` | Debugger address used by `DashboardBrowserClient` |
| `V7_CHROMEDRIVER_PATH` | *(auto via `selenium-manager`)* | Optional explicit path override for `chromedriver` |

---

## 5. Local HTTP Control Service API (`127.0.0.1:9223`)

Bound strictly to loopback (`127.0.0.1`). All Qt widget interactions are marshaled safely onto the GUI thread.

**Request guard (403 otherwise):** because the embedded browser itself can reach `127.0.0.1`, the server only accepts requests from local tools:
* `Host` must be `127.0.0.1:<port>`, `localhost:<port>` or `[::1]:<port>` (blocks DNS rebinding).
* No `Origin` header, and `Sec-Fetch-Site` absent or `none` (web pages send `same-origin`/`same-site`/`cross-site`; chromedriver sends `none`).
* `POST` bodies must be `Content-Type: application/json`; `OPTIONS` preflights are refused, so no page can send one cross-origin.
curl, urllib, `DashboardBrowserClient` and Selenium/chromedriver pass unchanged.

### Read / Inspection Endpoints (`GET`)

| Endpoint | Response | Description |
| :--- | :--- | :--- |
| `GET /health` | `application/json` | Service status, `api_url`, `cdp_url`, `debugger_address`, `raw_cdp_address`, `browser_tab_active`, `tab_count`, `active_tab_index`, active `url`/`title`, `devtools_open`. |
| `GET /tabs` | `application/json` | `{ "tabs": [...], "cdp_targets": [...] }` listing all inner `BrowserPanel` tabs plus raw CDP targets. |
| `GET /pins` | `application/json` | Active tab's ordered `{"pins": [...]}`. Each pin has a stable document-local `pin_id` and a display number `n`. |
| `GET /context` | `application/json` | Active tab's `tab_id`, `doc_id`, `page_title`, `page_url`, `selection` (2,000 characters), `pins`, `visible_text` (4,000 characters), `viewport` (w, h) and `approx_tokens` (serialized characters divided by four, rounded up). |
| `GET /read` | `application/json` | AI screen-read payload from the active tab: `{ "title", "url", "selection", "text" (up to 32k chars), "links": [{"text", "href"}, ...] (up to 60) }`. |
| `GET /html` | `application/json` | Live DOM of the active tab for BeautifulSoup/lxml: `{ "title", "url", "html", "length", "truncated" }`. Optional `?max_chars=N` (cap 2,000,000). Includes content added by page scripts. |
| `GET /screenshot` | `image/png` | PNG viewport capture of the currently active inner browser tab (for vision models). |
| `GET /json/version` | `application/json` | Selenium-compatible CDP version metadata (`"Browser": "Chrome/<ver>"`). |
| `GET /json` / `/json/*` | `application/json` | Proxied CDP target list from `127.0.0.1:9222`. |

### Control Endpoints (`POST`, JSON Body)

| Endpoint | JSON Body | Description |
| :--- | :--- | :--- |
| `POST /pins/clear` | `{}` | Removes all pins and outlines in the active tab. Returns `{"ok":true}` after the page confirms. |
| `POST /focus` | `{}` | Switches `v7_dashboard` Column 1/2 to the **Browser** tab. |
| `POST /navigate` | `{"url": "https://...", "focus": true}` | Navigates the active inner tab to `url` (optionally focusing the Browser tab first). |
| `POST /tabs/new` | `{"url": "https://...", "focus": true}` | Opens a new inner browser tab (defaults to `home_url` if `url` omitted). |
| `POST /tabs/select` | `{"index": 0}` | Switches to inner tab at `index`. |
| `POST /tabs/close` | `{"index": -1}` | Closes inner tab at `index` (`-1` closes the current tab). |
| `POST /devtools` | `{"visible": true}` *(or `{}` to toggle)* | Shows, hides, or toggles the Chromium DevTools pane. |

### Attaching browser context

Hover over an element and press **Alt+Space** to pin or unpin it. Pinning a ninth element removes the oldest. Highlighting text also activates the composer chip. Right-click **Ask Void about this** to attach a target and focus the chat input. Use **×** to drop the attachment.

The chip estimates the selected content size before the viewport excerpt and formatting. A typed or spoken turn includes up to 6,000 characters from one document. Only the user's words appear in the bubble. A failed turn retains its attachments. A successful turn clears the submitted snapshot, preserving later additions. Reloading, closing or navigating away drops that document's attachments. A fragment-only change preserves pins.

`DashboardBrowserClient.get_pins()` returns a list. `clear_pins()` and `read_context()` return response dictionaries. Tool URLs are raw and may contain private data. Avoid logging payloads. The model receives HTTP(S) URLs stripped of credentials, fragments and query parameters other than `q`, `query`, `search` and `page`. Page text and permitted URL parts can still contain sensitive information.

Open shadow targets use the outermost host as `selector` and a host-first `shadow_path`. Selection supports same-origin frames. Pointing stops at frame boundaries and closed shadow hosts.

### Quick `curl` Examples

```bash
API="http://127.0.0.1:${V7_BROWSER_API_PORT:-9223}"

# Check status and debugger address
curl -s "$API/health" | python3 -m json.tool

# Focus the Browser tab and open a URL
curl -s -X POST "$API/navigate" \
  -H 'Content-Type: application/json' \
  -d '{"url": "https://example.com", "focus": true}'

# Open DevTools
curl -s -X POST "$API/devtools" \
  -H 'Content-Type: application/json' \
  -d '{"visible": true}'

# Screen-read active page text & links
curl -s "$API/read" | python3 -m json.tool

# Save a PNG screenshot of the active tab
curl -s "$API/screenshot" -o /tmp/browser_view.png
```

---

## 6. Python & Selenium Usage

### Recommended: `DashboardBrowserClient`

`custom_libs/browser_selenium.py` combines the Qt HTTP API and Selenium WebDriver in one context manager. It automatically resolves `chromedriver 140`, skips the Dashboard chat (`localhost`) and `devtools://` handles, and **detaches cleanly** on exit without closing `v7_dashboard`.

```python
import sys
sys.path.insert(0, "/python/custom_libs")

from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from browser_selenium import DashboardBrowserClient

with DashboardBrowserClient() as browser:
    # 1. Bring the Browser tab into view in v7_dashboard
    browser.focus_browser_tab()

    # 2. Drive the embedded tab with full Selenium WebDriver
    browser.open("https://example.com")
    heading = browser.driver.find_element(By.TAG_NAME, "h1").text
    print("H1:", heading)

    # 3. Open a second inner tab via Qt and switch Selenium to it
    browser.new_tab("https://www.google.com")
    search_box = browser.driver.find_element(By.NAME, "q")
    search_box.send_keys("PySide6 QtWebEngine" + Keys.RETURN)

    # 4. AI screen reading (fast DOM text + links, or PNG bytes for vision models)
    page_data = browser.read_text()
    print(page_data["title"], len(page_data["text"]), "chars")

    # 5. Page HTML for BeautifulSoup (no Selenium needed)
    soup = browser.soup()                      # BeautifulSoup(html, "lxml")
    titles = [h.get_text(strip=True) for h in soup.select("h1, h2")]
    raw = browser.read_html(max_chars=200_000) # {title, url, html, length, truncated}

    png_bytes = browser.screenshot_png()
    with open("/tmp/v7_browser.png", "wb") as f:
        f.write(png_bytes)

    # 5. Toggle Chromium DevTools on/off
    browser.set_devtools(True)
```

### Raw Selenium (Without the Wrapper)

If you want to attach standard Selenium directly:

```python
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service

opts = Options()
opts.add_experimental_option("debuggerAddress", "127.0.0.1:9223")

# Use the cached Chromium 140 chromedriver (matches PySide6 6.12.0 QtWebEngine)
service = Service(
    executable_path="/python/.cache/selenium/chromedriver/linux64/140.0.7339.207/chromedriver"
)
driver = webdriver.Chrome(service=service, options=opts)

# Skip Dashboard chat (localhost) and DevTools (devtools://) handles
for handle in driver.window_handles:
    driver.switch_to.window(handle)
    if not driver.current_url.startswith(("https://localhost/", "http://localhost/", "devtools://")):
        break

print(driver.title, driver.current_url)

# IMPORTANT: Stop the driver service instead of calling driver.quit()
# so you don't close v7_dashboard's embedded tabs.
driver.service.stop()
```

---

## 7. Launching & Restarting `v7_dashboard` on Wayland

```bash
# Stop any prior instance safely
for p in $(pgrep -x python || true); do
  if tr '\0' ' ' < "/proc/$p/cmdline" 2>/dev/null | grep -q 'bin/v7_dashboard'; then
    kill "$p" 2>/dev/null || true
  fi
done
sleep 0.6

# Launch against the active Wayland socket
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
sock=$(ls -1 "$XDG_RUNTIME_DIR"/wayland-* 2>/dev/null | grep -v '\.lock$' | head -n 1 || true)
[ -n "$sock" ] && export WAYLAND_DISPLAY="$(basename "$sock")"
export QT_QPA_PLATFORM="${QT_QPA_PLATFORM:-wayland}"

nohup /python/.venv/bin/python /python/bin/v7_dashboard >/tmp/v7_dashboard.log 2>&1 </dev/null &
```

Verify startup in `/tmp/v7_dashboard.log`:
* `DevTools listening on ...:9222/devtools/browser/...`
* `[browser-api] listening on ...:9223 | Selenium/CDP debuggerAddress=127.0.0.1:9222`
* `Frameless overlay + Dashboard WebView ready | platform=wayland`

---

## 8. Operational Caveats & Troubleshooting

* **Never call `driver.quit()` when detaching Selenium:** Calling `driver.quit()` sends a browser-close command over CDP that can close embedded tabs. Always use `DashboardBrowserClient` (context manager / `.detach()`) or `driver.service.stop()`.
* **OS-window Selenium commands are unsupported:** Calls like `driver.maximize_window()` or `driver.switch_to.new_window("tab")` do not control Qt's window/tab bar. Use `POST /tabs/new`, `POST /tabs/select`, and `POST /tabs/close` (or `browser.new_tab()`, `browser.select_tab()`, `browser.close_tab()`).
* **Always connect Selenium to `:9223`, not `:9222`:** Port `:9222` returns `"Browser": "Vulkan Window Pane/"`, which causes `SessionNotCreatedException: unrecognized Chrome version`. Port `:9223` rewrites that header to `"Chrome/140.0.7339.225"`.
* **Chromium / `chromedriver` version coupling:** If `PySide6` is upgraded in `/python/.venv`, `resolve_chromedriver()` automatically queries QtWebEngine's new Chromium major version and fetches the matching `chromedriver` via `selenium-manager`.
* **Raw CDP `:9222` accepts any WebSocket origin:** QtWebEngine adds `--remote-allow-origins=*` when remote debugging is on. Pages can't list targets on `:9222` (Chromium checks `Host` on `/json`) and `:9223` now refuses page requests, so target IDs stay private, but treat `:9222` as fully trusted-local only.
* **Security boundary:** Both `:9222` and `:9223` bind strictly to `127.0.0.1`. Do **not** expose either port over `0.0.0.0` or a public Cloudflare Tunnel—unauthenticated CDP access grants full control over every page and cookie in the embedded browser profile.

---

## 9. Follow-Up Tasks / Integration Roadmap

- [ ] Verify browser context on mobile under KDE Wayland with `--client_id mobile-v7-test`. If KRunner intercepts Alt+Space, set `PIN_SHORTCUT` to `Ctrl+Shift+Space` and repeat the live checks.
- [ ] **Expose Browser Tools via MCP:** Wrap `DashboardBrowserClient` actions (`browser_open`, `browser_read`, `browser_click`, `browser_type`, `browser_screenshot`, `browser_tabs`, `browser_devtools`) as narrow tools in `bin/void_mcp_server.py` (or a dedicated local stdio MCP server) so Gideon / Claude / Codex can drive and screen-read the dashboard browser directly.
- [ ] **Persist Open Tabs Across Restarts (Optional):** Save/restore open `BrowserPanel` URLs in `~/.void_dashboard/settings.json` alongside theme and instruction-set state.
- [ ] **Set-of-Mark Overlay (Optional):** Inject numbered bounding-box tags over clickable DOM elements before `/screenshot` so vision models can click by element ID instead of raw coordinates.
