"""Lightweight local HTTP control service for v7_dashboard's embedded BrowserPanel.

Exposes a 127.0.0.1-only JSON/PNG API (default port 9223) alongside QtWebEngine's
Chromium remote-debugging / Selenium CDP port (default 127.0.0.1:9222).
"""

from __future__ import annotations

import json
import os
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

from PySide6.QtCore import QBuffer, QIODevice, QObject, Qt, Signal
from PySide6.QtWebEngineCore import qWebEngineChromiumVersion


DEFAULT_API_HOST = "127.0.0.1"
DEFAULT_API_PORT = int(os.environ.get("V7_BROWSER_API_PORT", "9223"))
DEFAULT_CDP_ADDR = os.environ.get("QTWEBENGINE_REMOTE_DEBUGGING", "127.0.0.1:9222")
HTML_MAX_CHARS = 2_000_000  # cap for GET /html; pages larger than this come back truncated


class _QtMainThreadBridge(QObject):
    """Marshals work items from HTTP worker threads onto the Qt GUI thread."""

    _dispatch = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._dispatch.connect(self._run_on_main, Qt.ConnectionType.QueuedConnection)

    def _run_on_main(self, item: tuple) -> None:
        fn, result_box, done = item
        try:
            fn(
                lambda val: self._finish(result_box, done, ok=True, val=val),
                lambda err: self._finish(result_box, done, ok=False, val=err),
            )
        except Exception as exc:  # noqa: BLE001
            self._finish(result_box, done, ok=False, val=exc)

    @staticmethod
    def _finish(result_box: dict, done: threading.Event, *, ok: bool, val: Any) -> None:
        if not done.is_set():
            result_box["ok"] = ok
            result_box["value"] = val
            done.set()

    def call(self, fn: Callable[[Callable, Callable], None], timeout: float = 10.0) -> Any:
        done = threading.Event()
        result_box: dict[str, Any] = {}
        self._dispatch.emit((fn, result_box, done))
        if not done.wait(timeout):
            raise TimeoutError("Timed out waiting for Qt GUI thread")
        if not result_box.get("ok", False):
            err = result_box.get("value")
            if isinstance(err, BaseException):
                raise err
            raise RuntimeError(str(err))
        return result_box.get("value")


def _fetch_cdp_targets(cdp_addr: str) -> list[dict]:
    try:
        with urllib.request.urlopen(f"http://{cdp_addr}/json", timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            return data if isinstance(data, list) else []
    except Exception:  # noqa: BLE001
        return []


class BrowserControlServer:
    """Thread-safe 127.0.0.1 HTTP server exposing BrowserPanel & Selenium hook metadata."""

    def __init__(
        self,
        window,
        browser_panel,
        *,
        host: str = DEFAULT_API_HOST,
        port: int = DEFAULT_API_PORT,
        cdp_addr: str = DEFAULT_CDP_ADDR,
    ) -> None:
        self.window = window
        self.browser = browser_panel
        self.host = host
        self.port = port
        self.cdp_addr = cdp_addr
        self._bridge = _QtMainThreadBridge(window)
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> bool:
        if self.port <= 0:
            return False
        service = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:  # noqa: A002
                pass

            def _send_json(self, code: int, payload: Any) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _send_bytes(self, code: int, content_type: str, data: bytes) -> None:
                self.send_response(code)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _refuse_untrusted(self, *, post: bool) -> bool:
                """Send 403 and return True unless the request comes from a local tool.

                The embedded browser (and any other browser on this host) can reach
                127.0.0.1, so a web page could otherwise drive this API. Browsers send
                Origin and/or a Sec-Fetch-Site other than "none" on page-initiated
                requests; curl, urllib and Selenium send neither, and chromedriver sends
                only Sec-Fetch-Site: none. A Host check stops DNS rebinding, and requiring
                a JSON body on POST forces a CORS preflight, which this server never grants.
                """
                host = (self.headers.get("Host") or "").strip().lower()
                allowed = {f"{name}:{service.port}" for name in ("127.0.0.1", "localhost", "[::1]")}
                reason = ""
                if host not in allowed:
                    reason = "Host must be 127.0.0.1, localhost or [::1] with this port"
                elif self.headers.get("Origin") is not None or (
                        self.headers.get("Sec-Fetch-Site") or "none").lower() != "none":
                    # Sec-Fetch-Site "none" = not started by a page (chromedriver sends it,
                    # as does a URL typed into a browser); pages send same-origin/same-site/cross-site.
                    reason = "Requests from web pages are not accepted"
                elif post and int(self.headers.get("Content-Length", "0") or 0) > 0 and not (
                        self.headers.get("Content-Type") or "").lower().startswith("application/json"):
                    reason = "POST body must be Content-Type: application/json"
                if reason:
                    self._send_json(403, {"error": reason})
                    return True
                return False

            def do_OPTIONS(self) -> None:  # noqa: N802
                self._send_json(403, {"error": "Cross-origin requests are not accepted"})

            def _read_json(self) -> dict:
                length = int(self.headers.get("Content-Length", "0") or 0)
                if length <= 0:
                    return {}
                raw = self.rfile.read(length).decode("utf-8", errors="replace")
                data = json.loads(raw) if raw.strip() else {}
                return data if isinstance(data, dict) else {}

            def do_GET(self) -> None:  # noqa: N802
                if self._refuse_untrusted(post=False):
                    return
                parsed = urlparse(self.path)
                path = parsed.path.rstrip("/") or "/"
                try:
                    if path == "/health":
                        self._send_json(200, service.get_health())
                    elif path == "/tabs":
                        self._send_json(200, service.get_tabs())
                    elif path == "/pins":
                        self._send_json(200, service.get_pins())
                    elif path == "/context":
                        self._send_json(200, service.read_context())
                    elif path == "/read":
                        self._send_json(200, service.read_page_text())
                    elif path == "/html":
                        query = parse_qs(parsed.query)
                        limit = int((query.get("max_chars") or [str(HTML_MAX_CHARS)])[0])
                        self._send_json(200, service.read_page_html(max(1, min(limit, HTML_MAX_CHARS))))
                    elif path == "/screenshot":
                        png = service.capture_screenshot_png()
                        self._send_bytes(200, "image/png", png)
                    elif path == "/json/version":
                        self._send_json(200, service.proxy_cdp_version())
                    elif path == "/json" or path.startswith("/json/"):
                        data, ctype = service.proxy_cdp_http(self.path)
                        self._send_bytes(200, ctype, data)
                    else:
                        self._send_json(404, {"error": f"Unknown endpoint: {path}"})
                except Exception as exc:  # noqa: BLE001
                    self._send_json(500, {"error": repr(exc)})

            def do_POST(self) -> None:  # noqa: N802
                if self._refuse_untrusted(post=True):
                    return
                path = urlparse(self.path).path.rstrip("/") or "/"
                try:
                    body = self._read_json()
                    if path == "/pins/clear":
                        self._send_json(200, service.clear_pins())
                    elif path == "/focus":
                        self._send_json(200, service.focus_browser_tab())
                    elif path == "/navigate":
                        url = str(body.get("url", "")).strip()
                        if not url:
                            self._send_json(400, {"error": "Missing 'url'"})
                            return
                        focus = bool(body.get("focus", True))
                        self._send_json(200, service.navigate(url, focus=focus))
                    elif path == "/tabs/new":
                        url = body.get("url")
                        focus = bool(body.get("focus", True))
                        self._send_json(200, service.new_tab(url=url, focus=focus))
                    elif path == "/tabs/select":
                        idx = int(body.get("index", 0))
                        self._send_json(200, service.select_tab(idx))
                    elif path == "/tabs/close":
                        idx = int(body.get("index", -1))
                        self._send_json(200, service.close_tab(idx))
                    elif path == "/devtools":
                        visible = body.get("visible", None)
                        self._send_json(200, service.set_devtools(visible))
                    else:
                        self._send_json(404, {"error": f"Unknown endpoint: {path}"})
                except Exception as exc:  # noqa: BLE001
                    self._send_json(500, {"error": repr(exc)})

        try:
            ThreadingHTTPServer.allow_reuse_address = True
            self._httpd = ThreadingHTTPServer((self.host, self.port), Handler)
            self._httpd.daemon_threads = True
            self._thread = threading.Thread(
                target=self._httpd.serve_forever,
                name="v7-browser-api",
                daemon=True,
            )
            self._thread.start()
            print(
                f"[browser-api] listening on http://{self.host}:{self.port} | "
                f"Selenium/CDP debuggerAddress={self.cdp_addr}",
                flush=True,
            )
            return True
        except OSError as exc:
            print(f"[browser-api] WARNING: failed to bind {self.host}:{self.port}: {exc!r}", flush=True)
            self._httpd = None
            return False

    def stop(self) -> None:
        if self._httpd is not None:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:  # noqa: BLE001
                pass
            self._httpd = None

    # ------------------------------------------------- main-thread actions

    def _browser_tab_index(self) -> int | None:
        try:
            return self.window.tab_panels.index(self.browser)
        except ValueError:
            return None

    def _ensure_browser_focused_on_main(self) -> bool:
        idx = self._browser_tab_index()
        if idx is None:
            return False
        if self.window.active_tab != idx:
            self.window._switch_tab(idx)
        return True

    def get_health(self) -> dict:
        def work(resolve, _reject):
            idx = self._browser_tab_index()
            resolve(
                {
                    "status": "ok",
                    "api_url": f"http://{self.host}:{self.port}",
                    "cdp_url": f"http://{self.cdp_addr}",
                    "debugger_address": f"{self.host}:{self.port}",
                    "raw_cdp_address": self.cdp_addr,
                    "browser_tab_active": (idx is not None and self.window.active_tab == idx),
                    "tab_count": self.browser.tabs.count(),
                    "active_tab_index": self.browser.tabs.currentIndex(),
                    "url": self.browser.current_url(),
                    "title": self.browser.current_title(),
                    "devtools_open": self.browser.devtools_btn.isChecked(),
                }
            )

        return self._bridge.call(work)

    def get_tabs(self) -> dict:
        def work(resolve, _reject):
            tabs = []
            cur = self.browser.tabs.currentIndex()
            for i in range(self.browser.tabs.count()):
                v = self.browser.tabs.widget(i)
                tabs.append(
                    {
                        "index": i,
                        "title": v.title() if hasattr(v, "title") else "",
                        "url": v.url().toString() if hasattr(v, "url") else "",
                        "active": (i == cur),
                    }
                )
            resolve(tabs)

        tabs = self._bridge.call(work)
        return {
            "tabs": tabs,
            "cdp_targets": _fetch_cdp_targets(self.cdp_addr),
        }

    def focus_browser_tab(self) -> dict:
        def work(resolve, _reject):
            ok = self._ensure_browser_focused_on_main()
            resolve({"ok": ok, "active_tab": self.window.active_tab})

        return self._bridge.call(work)

    def navigate(self, url: str, *, focus: bool = True) -> dict:
        def work(resolve, _reject):
            if focus:
                self._ensure_browser_focused_on_main()
            self.browser.open_url(url)
            resolve(
                {
                    "ok": True,
                    "requested_url": url,
                    "active_tab_index": self.browser.tabs.currentIndex(),
                }
            )

        return self._bridge.call(work)

    def new_tab(self, *, url: str | None = None, focus: bool = True) -> dict:
        def work(resolve, _reject):
            if focus:
                self._ensure_browser_focused_on_main()
            self.browser.add_tab(url or self.browser.home_url)
            resolve(
                {
                    "ok": True,
                    "tab_count": self.browser.tabs.count(),
                    "active_tab_index": self.browser.tabs.currentIndex(),
                }
            )

        return self._bridge.call(work)

    def select_tab(self, index: int) -> dict:
        def work(resolve, _reject):
            if not (0 <= index < self.browser.tabs.count()):
                resolve({"ok": False, "error": f"Invalid tab index {index}"})
                return
            self.browser.tabs.setCurrentIndex(index)
            resolve(
                {
                    "ok": True,
                    "active_tab_index": self.browser.tabs.currentIndex(),
                    "url": self.browser.current_url(),
                    "title": self.browser.current_title(),
                }
            )

        return self._bridge.call(work)

    def close_tab(self, index: int) -> dict:
        def work(resolve, _reject):
            target = self.browser.tabs.currentIndex() if index < 0 else index
            self.browser._close_tab(target)
            resolve(
                {
                    "ok": True,
                    "tab_count": self.browser.tabs.count(),
                    "active_tab_index": self.browser.tabs.currentIndex(),
                }
            )

        return self._bridge.call(work)

    def set_devtools(self, visible: bool | None) -> dict:
        def work(resolve, _reject):
            if visible is None:
                self.browser.devtools_btn.toggle()
            else:
                self.browser.devtools_btn.setChecked(bool(visible))
            resolve({"ok": True, "devtools_open": self.browser.devtools_btn.isChecked()})

        return self._bridge.call(work)

    def get_pins(self) -> dict:
        def work(resolve, _reject):
            self.browser.get_pins(lambda pins: resolve({"pins": pins}))
        return self._bridge.call(work)

    def clear_pins(self) -> dict:
        def work(resolve, _reject):
            self.browser.clear_pins(callback=lambda ok: resolve({"ok": ok}))
        return self._bridge.call(work)

    def read_context(self) -> dict:
        def work(resolve, _reject):
            self.browser.read_context(resolve)
        return self._bridge.call(work, timeout=12.0)

    def read_page_text(self) -> dict:
        def work(resolve, _reject):
            self.browser.read_page_text(lambda data: resolve(data or {}))

        return self._bridge.call(work, timeout=12.0)

    def read_page_html(self, max_chars: int = 0) -> dict:
        """Full serialized DOM of the active tab, for BeautifulSoup/lxml on the caller's side."""
        limit = max_chars or HTML_MAX_CHARS

        def work(resolve, _reject):
            self.browser.read_page_html(lambda data: resolve(data or {}), limit)

        return self._bridge.call(work, timeout=15.0)

    def capture_screenshot_png(self) -> bytes:
        def work(resolve, reject):
            pm = self.browser.capture_viewport()
            if pm is None or pm.isNull():
                reject(RuntimeError("No active browser view to capture"))
                return
            buf = QBuffer()
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            ok = pm.save(buf, "PNG")
            data = bytes(buf.data())
            buf.close()
            if not ok:
                reject(RuntimeError("Failed to encode PNG screenshot"))
                return
            resolve(data)

        return self._bridge.call(work, timeout=12.0)

    def proxy_cdp_version(self) -> dict:
        """Return QtWebEngine /json/version with a Chrome/<ver> Browser string for chromedriver."""
        with urllib.request.urlopen(f"http://{self.cdp_addr}/json/version", timeout=3.0) as resp:
            info = json.loads(resp.read().decode("utf-8", errors="replace"))
        try:
            ver = str(qWebEngineChromiumVersion())
        except Exception:  # noqa: BLE001
            ver = "140.0.0.0"
        info["Browser"] = f"Chrome/{ver}"
        return info

    def proxy_cdp_http(self, raw_path: str) -> tuple[bytes, str]:
        with urllib.request.urlopen(f"http://{self.cdp_addr}{raw_path}", timeout=3.0) as resp:
            ctype = resp.headers.get("Content-Type", "application/json; charset=utf-8")
            return resp.read(), ctype
