"""Local Chrome app-mode webview renderer for Argon-4 MCP model outputs."""

from __future__ import annotations

import asyncio
import html
import http.server
import json
import os
import platform
import secrets
import shutil
import socketserver
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any

from .bridge import ShellBridge
from .config import ChromeWebviewConfig
from .debugger import ShellDebugger

_LOOPBACK_HOST = "127.0.0.1"
_LOOPBACK_SCHEME = "http"


def detect_chrome_binary(preferred: str = "auto") -> str | None:
    """Locate a locally installed Google Chrome or Chromium executable."""
    if preferred and preferred != "auto" and Path(preferred).exists():
        return preferred

    candidates: list[str] = [
        "google-chrome",
        "google-chrome-stable",
        "chromium",
        "chromium-browser",
        "chrome",
    ]
    for name in candidates:
        found = shutil.which(name)
        if found:
            return found

    system = platform.system()
    os_paths: list[str] = []
    if system == "Darwin":
        os_paths = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ]
    elif system == "Windows":
        local_app = os.environ.get("LOCALAPPDATA", "")
        prog_files = os.environ.get("PROGRAMFILES", r"C:\Program Files")
        prog_x86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
        os_paths = [
            os.path.join(prog_files, "Google", "Chrome", "Application", "chrome.exe"),
            os.path.join(prog_x86, "Google", "Chrome", "Application", "chrome.exe"),
            os.path.join(local_app, "Google", "Chrome", "Application", "chrome.exe"),
        ]

    for candidate in os_paths:
        if Path(candidate).exists():
            return candidate
    return None


def render_output_html(
    *,
    title: str,
    summary: str,
    command: str,
    thinking_steps: list[str] | None = None,
    parameters: list[dict[str, str]] | None = None,
    bridge_token: str = "",
) -> str:
    """Generate a self-contained HTML view matching the Argon-4 MCP workspace."""
    steps = thinking_steps or []
    params = parameters or []

    steps_markup = "".join(
        f"<li><span class='idx'>{i + 1:02d}</span><span>{html.escape(step)}</span></li>"
        for i, step in enumerate(steps)
    )
    rows_markup = "".join(
        "<tr>"
        f"<td><code>{html.escape(p.get('flag', ''))}</code></td>"
        f"<td>{html.escape(p.get('parameter', ''))}</td>"
        f"<td class='muted'>{html.escape(p.get('description', ''))}</td>"
        "</tr>"
        for p in params
    )

    escaped_cmd = html.escape(command)
    escaped_token = html.escape(bridge_token)

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Argon-4 MCP — Chrome Webview</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0; padding: 24px; background: #F1F5F9; color: #0F172A;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    }}
    .wrap {{ max-width: 860px; margin: 0 auto; display: grid; gap: 16px; }}
    .card {{ background: #FFF; border: 1px solid #E2E8F0; border-radius: 12px; padding: 20px; }}
    .eyebrow {{ font-size: 12px; font-weight: 600; color: #059669; margin-bottom: 6px; }}
    h1 {{ margin: 0 0 8px; font-size: 18px; }}
    p {{ margin: 0 0 14px; color: #475569; font-size: 14px; }}
    pre {{
      background: #F8FAFC; border: 1px solid #E2E8F0; border-radius: 10px;
      padding: 14px; overflow-x: auto; font-family: ui-monospace, Menlo, monospace; font-size: 13px;
    }}
    table {{ width: 100%; border-collapse: collapse; margin-top: 12px; font-size: 13px; }}
    th, td {{ text-align: left; padding: 10px 12px; border-bottom: 1px solid #E2E8F0; }}
    th {{ background: #F8FAFC; font-weight: 600; }}
    code {{ background: #F1F5F9; border: 1px solid #E2E8F0; border-radius: 5px; padding: 2px 6px; }}
    .muted {{ color: #475569; }}
    .steps {{ list-style: none; padding: 0; margin: 0; display: grid; gap: 8px; font-size: 13px; color: #475569; }}
    .steps li {{ display: flex; gap: 10px; }}
    .idx {{ color: #059669; font-weight: 700; font-family: ui-monospace, monospace; }}
    .actions {{ display: flex; gap: 10px; margin-top: 16px; }}
    button {{
      padding: 10px 18px; border-radius: 8px; font-weight: 600; font-size: 13px; cursor: pointer;
    }}
    .run {{ background: #10B981; color: #FFF; border: 0; }}
    .run:hover {{ background: #059669; }}
    .copy {{ background: #FFF; color: #0F172A; border: 1px solid #CBD5E1; }}
    #console {{
      display: none; margin-top: 14px; background: #0F172A; color: #E2E8F0;
      border-radius: 10px; padding: 14px; font-family: ui-monospace, monospace; font-size: 12px;
      white-space: pre-wrap;
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <section class="card">
      <div class="eyebrow">Argon-4 MCP · Local Chrome Webview</div>
      <h1>{html.escape(title)}</h1>
      <p>{html.escape(summary)}</p>
      <pre id="cmd">{escaped_cmd}</pre>
      {f"<table><thead><tr><th>Flag</th><th>Parameter</th><th>Description</th></tr></thead><tbody>{rows_markup}</tbody></table>" if rows_markup else ""}
      <div class="actions">
        <button class="run" onclick="runInBridge()">Run in Local Shell Bridge</button>
        <button class="copy" onclick="navigator.clipboard.writeText(document.getElementById('cmd').textContent)">Copy Command</button>
      </div>
      <div id="console"></div>
    </section>
    {f"<section class='card'><strong>Thinking Process ({len(steps)} steps)</strong><ol class='steps' style='margin-top:10px'>{steps_markup}</ol></section>" if steps_markup else ""}
  </div>
  <script>
    async function runInBridge() {{
      const out = document.getElementById('console');
      out.style.display = 'block';
      out.textContent = 'Running command via Argon-4 Python ShellBridge...';
      const res = await fetch('/api/exec', {{
        method: 'POST',
        headers: {{
          'Content-Type': 'application/json',
          'X-Argon4-Token': '{escaped_token}'
        }},
        body: JSON.stringify({{ command: document.getElementById('cmd').textContent }})
      }});
      const data = await res.json();
      out.textContent = '[exit ' + data.exit_code + ' · ' + data.duration_ms + 'ms]\\n' + (data.stdout || '') + (data.stderr ? '\\n[stderr]\\n' + data.stderr : '');
    }}
  </script>
</body>
</html>"""


class ChromeWebviewRenderer:
    """Serves rendered Argon-4 output on loopback and opens it in local Chrome --app mode."""

    def __init__(
        self,
        config: ChromeWebviewConfig,
        bridge: ShellBridge,
        debugger: ShellDebugger | None = None,
    ) -> None:
        self.config = config
        self.bridge = bridge
        self.debugger = debugger or ShellDebugger(bridge)

    def launch_app_window(
        self,
        *,
        title: str,
        summary: str,
        command: str,
        thinking_steps: list[str] | None = None,
        parameters: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        chrome_bin = detect_chrome_binary(self.config.binary_path)
        token = secrets.token_urlsafe(24)
        html_doc = render_output_html(
            title=title,
            summary=summary,
            command=command,
            thinking_steps=thinking_steps,
            parameters=parameters,
            bridge_token=token,
        )

        debugger = self.debugger

        class _Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

            def do_GET(self) -> None:  # noqa: N802
                encoded = html_doc.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def do_POST(self) -> None:  # noqa: N802
                if self.path != "/api/exec" or self.headers.get("X-Argon4-Token") != token:
                    self.send_response(403)
                    self.end_headers()
                    return
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                report = asyncio.run(debugger.validate_and_run(str(payload.get("command", ""))))
                if report.blocked:
                    reasons = report.sandbox_violations + report.safety_warnings
                    resp_obj: dict[str, Any] = {
                        "exit_code": 126,
                        "duration_ms": 0,
                        "stdout": "",
                        "stderr": "[blocked by argon4-mcp sandbox] " + "; ".join(reasons),
                        "blocked": True,
                        "sandbox_violations": report.sandbox_violations,
                        "safety_warnings": report.safety_warnings,
                    }
                elif report.execution is not None:
                    resp_obj = report.execution.to_dict()
                else:
                    resp_obj = {"exit_code": 1, "duration_ms": 0, "stdout": "", "stderr": "No execution result."}
                encoded = json.dumps(resp_obj).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

        server = socketserver.TCPServer((_LOOPBACK_HOST, 0), _Handler)
        port = server.server_address[1]
        url = f"{_LOOPBACK_SCHEME}://{_LOOPBACK_HOST}:{port}/"

        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        if chrome_bin is None:
            return {
                "launched": False,
                "url": url,
                "error": "Local Chrome/Chromium binary not found. Open the URL manually.",
            }

        cmd = [chrome_bin]
        if self.config.app_mode:
            cmd.append(f"--app={url}")
        else:
            cmd.append(url)
        cmd.append(f"--window-size={self.config.window_width},{self.config.window_height}")
        cmd.append("--no-first-run")

        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"launched": True, "url": url, "chrome_binary": chrome_bin}

    def capture_headless_screenshot(self, html_doc: str, output_png: str | Path) -> Path:
        """Use local Chrome headless mode to render an HTML output snapshot to PNG."""
        chrome_bin = detect_chrome_binary(self.config.binary_path)
        if chrome_bin is None:
            raise RuntimeError("Local Chrome binary not found for headless screenshot.")
        target = Path(output_png).resolve()
        with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as tmp:
            tmp.write(html_doc)
            tmp_path = Path(tmp.name)
        try:
            subprocess.run(
                [
                    chrome_bin,
                    "--headless=new",
                    f"--window-size={self.config.window_width},{self.config.window_height}",
                    f"--screenshot={target}",
                    tmp_path.as_uri(),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        finally:
            tmp_path.unlink(missing_ok=True)
        return target
