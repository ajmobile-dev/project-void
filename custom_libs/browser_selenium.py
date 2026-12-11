"""Selenium + local HTTP bridge client for controlling v7_dashboard's embedded browser.

Usage:
    from browser_selenium import DashboardBrowserClient

    with DashboardBrowserClient() as browser:
        browser.focus_browser_tab()
        browser.open("https://example.com")
        print(browser.read_text())
        # Full Selenium WebDriver access on browser.driver
        el = browser.driver.find_element("tag name", "h1")
        print(el.text)
"""

from __future__ import annotations

import json
import os
import subprocess
import urllib.request
from pathlib import Path
from typing import Any

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service


DEFAULT_DEBUGGER_ADDR = os.environ.get("V7_SELENIUM_DEBUGGER_ADDR", f"127.0.0.1:{os.environ.get('V7_BROWSER_API_PORT', '9223')}")
DEFAULT_API_URL = f"http://127.0.0.1:{os.environ.get('V7_BROWSER_API_PORT', '9223')}"
IGNORED_URL_PREFIXES = ("https://localhost/", "http://localhost/", "devtools://", "chrome-error://")


def _detect_chromium_version(debugger_addr: str) -> str | None:
    """Query QtWebEngine's /json/version endpoint to get its exact Chromium version."""
    try:
        with urllib.request.urlopen(f"http://{debugger_addr}/json/version", timeout=2.0) as resp:
            info = json.loads(resp.read().decode("utf-8", errors="replace"))
        browser = info.get("Browser", "")
        # e.g. "Chrome/140.0.7339.225" or "QtWebEngine/6.12.0 Chrome/140.0.7339.225"
        for token in browser.split():
            if token.startswith("Chrome/"):
                return token.split("/", 1)[1]
    except Exception:  # noqa: BLE001
        pass
    try:
        from PySide6.QtWebEngineCore import qWebEngineChromiumVersion

        return str(qWebEngineChromiumVersion())
    except Exception:  # noqa: BLE001
        return None


def resolve_chromedriver(debugger_addr: str = DEFAULT_DEBUGGER_ADDR) -> str:
    """Return path to a chromedriver matching QtWebEngine's Chromium version (auto-cached)."""
    override = os.environ.get("V7_CHROMEDRIVER_PATH")
    if override and Path(override).is_file():
        return override

    version = _detect_chromium_version(debugger_addr)
    major = version.split(".")[0] if version else None

    # Use Selenium 4's bundled selenium-manager to fetch/locate matching chromedriver
    import selenium

    sm_candidates = list(Path(selenium.__file__).parent.rglob("selenium-manager"))
    sm_bin = next((p for p in sm_candidates if "linux-x86_64" in str(p)), None) or (
        sm_candidates[0] if sm_candidates else None
    )
    if sm_bin is not None:
        cmd = [str(sm_bin), "--driver", "chromedriver", "--output", "json"]
        if major:
            cmd += ["--browser-version", major]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout)
            driver_path = data.get("result", {}).get("driver_path", "")
            if driver_path and Path(driver_path).is_file():
                return driver_path
        raise RuntimeError(
            f"selenium-manager failed to resolve chromedriver (major={major}): "
            f"{proc.stderr.strip() or proc.stdout.strip()}"
        )

    raise RuntimeError("Could not locate selenium-manager or V7_CHROMEDRIVER_PATH")


class DashboardBrowserClient:
    """Controls v7_dashboard's embedded Chromium browser via Selenium + local Qt control API."""

    def __init__(
        self,
        debugger_addr: str = DEFAULT_DEBUGGER_ADDR,
        api_url: str = DEFAULT_API_URL,
        auto_attach: bool = True,
    ) -> None:
        self.debugger_addr = debugger_addr
        self.api_url = api_url.rstrip("/")
        self.driver: webdriver.Chrome | None = None
        if auto_attach:
            self.attach()

    def __enter__(self) -> "DashboardBrowserClient":
        if self.driver is None:
            self.attach()
        return self

    def __exit__(self, _exc_type, _exc, _tb) -> None:
        self.detach()

    # ---------------------------------------------------- Qt Control API

    def _api_get(self, path: str) -> Any:
        with urllib.request.urlopen(f"{self.api_url}{path}", timeout=10.0) as resp:
            ctype = resp.headers.get("Content-Type", "")
            raw = resp.read()
            if "application/json" in ctype:
                return json.loads(raw.decode("utf-8", errors="replace"))
            return raw

    def _api_post(self, path: str, payload: dict | None = None) -> dict:
        body = json.dumps(payload or {}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.api_url}{path}",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10.0) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))

    def health(self) -> dict:
        return self._api_get("/health")

    def tabs(self) -> dict:
        return self._api_get("/tabs")

    def focus_browser_tab(self) -> dict:
        return self._api_post("/focus")

    def new_tab(self, url: str | None = None, focus: bool = True) -> dict:
        res = self._api_post("/tabs/new", {"url": url, "focus": focus})
        if self.driver is not None:
            self.switch_to_browser_handle()
        return res

    def select_tab(self, index: int) -> dict:
        res = self._api_post("/tabs/select", {"index": index})
        if self.driver is not None:
            self.switch_to_browser_handle(target_url=res.get("url"))
        return res

    def close_tab(self, index: int = -1) -> dict:
        return self._api_post("/tabs/close", {"index": index})

    def set_devtools(self, visible: bool | None = None) -> dict:
        return self._api_post("/devtools", {} if visible is None else {"visible": visible})

    def get_pins(self) -> list[dict]:
        return self._api_get("/pins")["pins"]

    def clear_pins(self) -> dict:
        return self._api_post("/pins/clear", {})

    def read_context(self) -> dict:
        return self._api_get("/context")

    def read_text(self) -> dict:
        return self._api_get("/read")

    def read_html(self, max_chars: int | None = None) -> dict:
        """Active tab's live DOM as HTML: {title, url, html, length, truncated}. No Selenium needed."""
        return self._api_get("/html" + (f"?max_chars={int(max_chars)}" if max_chars else ""))

    def soup(self, parser: str = "lxml"):
        """Active tab parsed with BeautifulSoup (lxml parser by default) for element navigation."""
        from bs4 import BeautifulSoup

        return BeautifulSoup(self.read_html()["html"], parser)

    def screenshot_png(self) -> bytes:
        return self._api_get("/screenshot")

    # -------------------------------------------------- Selenium Control

    def attach(self) -> webdriver.Chrome:
        driver_path = resolve_chromedriver(self.debugger_addr)
        opts = Options()
        opts.add_experimental_option("debuggerAddress", self.debugger_addr)
        service = Service(executable_path=driver_path)
        self.driver = webdriver.Chrome(service=service, options=opts)
        self.switch_to_browser_handle()
        return self.driver

    def detach(self) -> None:
        """Detach Selenium without closing the embedded v7_dashboard browser."""
        if self.driver is not None:
            try:
                # Avoid driver.quit() closing the host app's browser tabs; stop chromedriver service only.
                self.driver.service.stop()
            except Exception:  # noqa: BLE001
                pass
            self.driver = None

    def switch_to_browser_handle(self, target_url: str | None = None) -> str | None:
        """Switch Selenium to an actual BrowserPanel tab (skipping Dashboard chat & DevTools)."""
        if self.driver is None:
            return None
        chosen = None
        for handle in self.driver.window_handles:
            try:
                self.driver.switch_to.window(handle)
                url = self.driver.current_url or ""
            except Exception:  # noqa: BLE001
                continue
            if target_url and url == target_url:
                return handle
            if not url.startswith(IGNORED_URL_PREFIXES):
                chosen = handle
        if chosen is not None:
            self.driver.switch_to.window(chosen)
        return chosen

    def open(self, url: str) -> None:
        if self.driver is None:
            self.attach()
        assert self.driver is not None
        self.switch_to_browser_handle()
        self.driver.get(url)
