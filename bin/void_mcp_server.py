#!/usr/bin/env python3
"""Workspace-scoped MCP server for project-void.

Supports both Streamable HTTP (for remote clients like gemini.google.com via HTTPS tunnel
with built-in self-hosted single-user OAuth 2.1) and stdio (for local CLI clients like
Antigravity CLI `agy`).

Can optionally launch and manage `cloudflared` in-process via `--with-tunnel` (or
`VOID_WITH_TUNNEL=1`) for an all-in-one single-command startup and clean shutdown.

Environment variables:
    VOID_ROOT                 Workspace root directory (default: repo root, parent of bin/)
    VOID_MCP_TRANSPORT        Transport mode: "streamable-http" or "stdio" (default: streamable-http)
    VOID_MCP_HOST             Bind address for HTTP mode (default: 127.0.0.1)
    VOID_MCP_PORT             Bind port for HTTP mode (default: 8000)
    VOID_PUBLIC_URL           Public HTTPS base URL (e.g. https://<tunnel-hostname>).
                              Enables built-in OAuth 2.1 when paired with VOID_OAUTH_PASSPHRASE
                              and automatically adds its hostname to the DNS-rebinding allowlist.
                              Auto-detected from --tunnel-config when --with-tunnel is enabled.
    VOID_PUBLIC_HOST          Comma-separated extra hostnames/IPs for DNS-rebinding allowlist
    VOID_OAUTH_PASSPHRASE     Single-user passphrase for the /login OAuth consent page
    VOID_OAUTH_PASSPHRASE_FILE Optional file containing the passphrase (default fallback when
                              OAuth/tunnel is active: ~/.local/state/void-mcp/passphrase)
    VOID_OAUTH_STATE          OAuth state JSON path (default: ~/.local/state/void-mcp/oauth_state.json)
    VOID_MCP_LOG              Audit log file path (default: ~/.local/state/void-mcp/audit.log)
    VOID_WITH_TUNNEL          Set to 1/true to launch cloudflared alongside the HTTP server
    VOID_TUNNEL_NAME          Cloudflare named tunnel to run (default: void-mcp)
    VOID_TUNNEL_CONFIG        Path to cloudflared config.yml (default: ~/.cloudflared/config.yml)
"""

from __future__ import annotations

import argparse
import atexit
import hmac
import html
import json
import logging
import os
import platform
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from mcp.server import MCPServer
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    TokenError,
    construct_redirect_uri,
)
from mcp.server.auth.settings import (
    AuthSettings,
    ClientRegistrationOptions,
    RevocationOptions,
)
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from mcp.types import ToolAnnotations
from pydantic import AnyHttpUrl
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

DEFAULT_REPO_ROOT = Path(__file__).resolve().parent.parent
VOID_ROOT = Path(os.environ.get("VOID_ROOT", str(DEFAULT_REPO_ROOT))).expanduser().resolve()
STATE_DIR = Path.home() / ".local" / "state" / "void-mcp"
LOG_PATH = Path(os.environ.get("VOID_MCP_LOG", str(STATE_DIR / "audit.log"))).expanduser()
OAUTH_STATE_PATH = Path(
    os.environ.get("VOID_OAUTH_STATE", str(STATE_DIR / "oauth_state.json"))
).expanduser()
DEFAULT_PASSPHRASE_FILE = STATE_DIR / "passphrase"
DEFAULT_TUNNEL_CONFIG = Path.home() / ".cloudflared" / "config.yml"

MAX_OUTPUT = 16_000
DEFAULT_SCOPE = "void:workspace"
AUTH_CODE_TTL_SECONDS = 300
PENDING_LOGIN_TTL_SECONDS = 600
ACCESS_TOKEN_TTL_SECONDS = 3600
REFRESH_TOKEN_TTL_SECONDS = 30 * 24 * 3600


def _configure_logging() -> logging.Logger:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler(LOG_PATH, encoding="utf-8"),
        ],
    )
    return logging.getLogger("void-mcp")


logger = _configure_logging()


def _parse_bool_env(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _extract_hostname_from_tunnel_config(config_path: Path) -> str:
    """Read the first ingress hostname from a cloudflared YAML config without extra deps."""
    if not config_path.is_file():
        return ""
    pattern = re.compile(r"^\s*-?\s*hostname\s*:\s*['\"]?([^'\"\s#]+)['\"]?")
    try:
        for line in config_path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            match = pattern.match(line)
            if match:
                return match.group(1).strip()
    except OSError as exc:
        logger.warning("Could not read tunnel config %s: %s", config_path, exc)
    return ""


def _resolve_passphrase(passphrase_file_arg: str, allow_default_file: bool) -> str:
    env_pass = os.environ.get("VOID_OAUTH_PASSPHRASE", "").strip()
    if env_pass:
        return env_pass

    file_str = passphrase_file_arg.strip()
    candidate: Path | None = None
    explicit = False
    if file_str:
        candidate = Path(file_str).expanduser()
        explicit = True
    elif allow_default_file and DEFAULT_PASSPHRASE_FILE.is_file():
        candidate = DEFAULT_PASSPHRASE_FILE

    if candidate is None:
        return ""

    if not candidate.is_file():
        if explicit:
            logger.error("Passphrase file not found: %s", candidate)
            sys.exit(2)
        return ""

    try:
        mode = candidate.stat().st_mode & 0o777
        if mode & 0o077:
            logger.warning(
                "Passphrase file %s has loose permissions (%o); recommend: chmod 600 %s",
                candidate,
                mode,
                candidate,
            )
        return candidate.read_text(encoding="utf-8").strip()
    except OSError as exc:
        logger.error("Failed reading passphrase file %s: %s", candidate, exc)
        sys.exit(2)


class _CloudflaredTunnel:
    """Manages a child `cloudflared tunnel run` process alongside the MCP HTTP server."""

    def __init__(self, *, binary: str, config_path: Path, tunnel_name: str) -> None:
        self.binary = binary
        self.config_path = config_path
        self.tunnel_name = tunnel_name
        self._proc: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._launcher_thread: threading.Thread | None = None

    def _wait_for_origin(self, host: str, port: int, timeout: float) -> bool:
        probe_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
        deadline = time.monotonic() + timeout
        while not self._stop_event.is_set() and time.monotonic() < deadline:
            try:
                with socket.create_connection((probe_host, port), timeout=0.5):
                    return True
            except OSError:
                self._stop_event.wait(0.2)
        return False

    def _run_supervisor(self, host: str, port: int) -> None:
        if not self._wait_for_origin(host, port, timeout=15.0):
            if not self._stop_event.is_set():
                logger.warning(
                    "Local HTTP server %s:%d was not reachable within 15s; starting cloudflared anyway.",
                    host,
                    port,
                )
        if self._stop_event.is_set():
            return

        cmd = [
            self.binary,
            "tunnel",
            "--no-autoupdate",
            "--grace-period",
            "5s",
            "--config",
            str(self.config_path),
            "run",
            self.tunnel_name,
        ]
        logger.info("Starting cloudflared tunnel=%s config=%s", self.tunnel_name, self.config_path)
        with self._lock:
            if self._stop_event.is_set():
                return
            self._proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                start_new_session=True,
            )

        proc = self._proc
        assert proc is not None and proc.stdout is not None
        try:
            for line in proc.stdout:
                text = line.rstrip()
                if text:
                    logger.info("[cloudflared] %s", text)
        finally:
            proc.stdout.close()
            rc = proc.wait()
            if not self._stop_event.is_set():
                logger.error("cloudflared exited unexpectedly with code %d", rc)
                # Without the tunnel the server can't be reached: exit with an error so systemd
                # (Restart=on-failure in void_mcp_server.service) starts it again, tunnel and all.
                logging.shutdown()
                os._exit(3)

    def start(self, host: str, port: int) -> None:
        self._launcher_thread = threading.Thread(
            target=self._run_supervisor,
            args=(host, port),
            name="cloudflared-supervisor",
            daemon=True,
        )
        self._launcher_thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        with self._lock:
            proc = self._proc
        if proc is None or proc.poll() is not None:
            return
        logger.info("Stopping cloudflared tunnel=%s (pid=%d)...", self.tunnel_name, proc.pid)
        try:
            proc.terminate()
            proc.wait(timeout=7.0)
        except subprocess.TimeoutExpired:
            logger.warning("cloudflared did not exit within 7s; sending SIGKILL.")
            proc.kill()
            proc.wait(timeout=3.0)
        except OSError:
            pass


@dataclass
class _PendingLogin:
    client_id: str
    client_name: str
    params: AuthorizationParams
    expires_at: float


class SingleUserOAuthProvider(
    OAuthAuthorizationServerProvider[AuthorizationCode, RefreshToken, AccessToken]
):
    """Self-hosted single-user OAuth 2.1 provider with PKCE, DCR, and disk persistence."""

    def __init__(
        self,
        *,
        issuer_url: str,
        resource_server_url: str,
        passphrase: str,
        state_path: Path,
    ) -> None:
        self.issuer_url = issuer_url.rstrip("/")
        self.resource_server_url = resource_server_url.rstrip("/")
        self._passphrase = passphrase
        self.state_path = state_path
        self.clients: dict[str, OAuthClientInformationFull] = {}
        self.pending_logins: dict[str, _PendingLogin] = {}
        self.auth_codes: dict[str, AuthorizationCode] = {}
        self.access_tokens: dict[str, AccessToken] = {}
        self.refresh_tokens: dict[str, RefreshToken] = {}
        self.refresh_resources: dict[str, str] = {}
        self._load_state()

    def _load_state(self) -> None:
        if not self.state_path.exists():
            return
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Could not read OAuth state %s: %s", self.state_path, exc)
            return

        now = time.time()
        for cid, data in raw.get("clients", {}).items():
            try:
                self.clients[cid] = OAuthClientInformationFull.model_validate(data)
            except Exception as exc:
                logger.warning("Skipping invalid stored OAuth client %s: %s", cid, exc)

        for tok, data in raw.get("access_tokens", {}).items():
            try:
                parsed = AccessToken.model_validate(data)
                if parsed.expires_at is None or parsed.expires_at > now:
                    self.access_tokens[tok] = parsed
            except Exception:
                continue

        for tok, data in raw.get("refresh_tokens", {}).items():
            try:
                parsed = RefreshToken.model_validate(data)
                if parsed.expires_at is None or parsed.expires_at > now:
                    self.refresh_tokens[tok] = parsed
            except Exception:
                continue

        self.refresh_resources = {
            tok: res
            for tok, res in raw.get("refresh_resources", {}).items()
            if tok in self.refresh_tokens
        }
        logger.info(
            "Loaded OAuth state from %s (clients=%d access_tokens=%d refresh_tokens=%d)",
            self.state_path,
            len(self.clients),
            len(self.access_tokens),
            len(self.refresh_tokens),
        )

    def _save_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "clients": {
                cid: client.model_dump(mode="json")
                for cid, client in self.clients.items()
            },
            "access_tokens": {
                tok: obj.model_dump(mode="json")
                for tok, obj in self.access_tokens.items()
            },
            "refresh_tokens": {
                tok: obj.model_dump(mode="json")
                for tok, obj in self.refresh_tokens.items()
            },
            "refresh_resources": self.refresh_resources,
        }
        tmp_path = self.state_path.with_suffix(".tmp")
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, self.state_path)

    def _prune_expired(self) -> None:
        now = time.time()
        self.pending_logins = {
            k: v for k, v in self.pending_logins.items() if v.expires_at > now
        }
        self.auth_codes = {
            k: v for k, v in self.auth_codes.items() if v.expires_at > now
        }

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        return self.clients.get(client_id)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        if not client_info.client_id:
            raise ValueError("client_id is required")
        self.clients[client_info.client_id] = client_info
        self._save_state()
        logger.info(
            "Registered OAuth client client_id=%s name=%r",
            client_info.client_id,
            client_info.client_name,
        )

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        self._prune_expired()
        if not client.client_id:
            raise AuthorizeError(error="invalid_client", error_description="Missing client_id")

        login_id = secrets.token_urlsafe(24)
        self.pending_logins[login_id] = _PendingLogin(
            client_id=client.client_id,
            client_name=client.client_name or client.client_id,
            params=params,
            expires_at=time.time() + PENDING_LOGIN_TTL_SECONDS,
        )
        logger.info("OAuth authorize initiated for client_id=%s", client.client_id)
        return f"{self.issuer_url}/login?id={login_id}"

    def get_pending_login(self, login_id: str) -> _PendingLogin | None:
        self._prune_expired()
        return self.pending_logins.get(login_id)

    def complete_login(self, login_id: str, passphrase: str) -> tuple[bool, str]:
        self._prune_expired()
        pending = self.pending_logins.get(login_id)
        if not pending:
            return False, "Authorization request expired or invalid. Please retry from your client."

        if not hmac.compare_digest(passphrase, self._passphrase):
            logger.warning("Failed OAuth login attempt for client_id=%s", pending.client_id)
            return False, "Invalid passphrase."

        self.pending_logins.pop(login_id, None)
        code = secrets.token_urlsafe(32)
        scopes = pending.params.scopes or [DEFAULT_SCOPE]
        self.auth_codes[code] = AuthorizationCode(
            code=code,
            scopes=scopes,
            expires_at=time.time() + AUTH_CODE_TTL_SECONDS,
            client_id=pending.client_id,
            code_challenge=pending.params.code_challenge,
            redirect_uri=pending.params.redirect_uri,
            redirect_uri_provided_explicitly=pending.params.redirect_uri_provided_explicitly,
            resource=pending.params.resource,
        )
        logger.info("OAuth login approved for client_id=%s", pending.client_id)
        redirect_url = construct_redirect_uri(
            str(pending.params.redirect_uri),
            code=code,
            state=pending.params.state,
        )
        return True, redirect_url

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        self._prune_expired()
        stored = self.auth_codes.get(authorization_code)
        if not stored or stored.client_id != client.client_id:
            return None
        return stored

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        if authorization_code.code not in self.auth_codes:
            raise TokenError(error="invalid_grant", error_description="Authorization code invalid or already used")
        self.auth_codes.pop(authorization_code.code, None)

        now = int(time.time())
        access_str = f"void_at_{secrets.token_urlsafe(32)}"
        refresh_str = f"void_rt_{secrets.token_urlsafe(32)}"
        scopes = authorization_code.scopes or [DEFAULT_SCOPE]
        resource = authorization_code.resource or self.resource_server_url

        self.access_tokens[access_str] = AccessToken(
            token=access_str,
            client_id=client.client_id or authorization_code.client_id,
            scopes=scopes,
            expires_at=now + ACCESS_TOKEN_TTL_SECONDS,
            resource=resource,
        )
        self.refresh_tokens[refresh_str] = RefreshToken(
            token=refresh_str,
            client_id=client.client_id or authorization_code.client_id,
            scopes=scopes,
            expires_at=now + REFRESH_TOKEN_TTL_SECONDS,
        )
        self.refresh_resources[refresh_str] = resource
        self._save_state()
        logger.info("Issued OAuth tokens for client_id=%s", client.client_id)

        return OAuthToken(
            access_token=access_str,
            token_type="Bearer",
            expires_in=ACCESS_TOKEN_TTL_SECONDS,
            scope=" ".join(scopes),
            refresh_token=refresh_str,
        )

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        stored = self.refresh_tokens.get(refresh_token)
        if not stored or stored.client_id != client.client_id:
            return None
        if stored.expires_at is not None and stored.expires_at <= time.time():
            self.refresh_tokens.pop(refresh_token, None)
            self.refresh_resources.pop(refresh_token, None)
            self._save_state()
            return None
        return stored

    async def exchange_refresh_token(
        self,
        client: OAuthClientInformationFull,
        refresh_token: RefreshToken,
        scopes: list[str],
    ) -> OAuthToken:
        if refresh_token.token not in self.refresh_tokens:
            raise TokenError(error="invalid_grant", error_description="Refresh token invalid")

        resource = self.refresh_resources.pop(refresh_token.token, self.resource_server_url)
        self.refresh_tokens.pop(refresh_token.token, None)

        granted_scopes = scopes if scopes else refresh_token.scopes
        if scopes and not set(scopes).issubset(set(refresh_token.scopes)):
            raise TokenError(error="invalid_scope", error_description="Requested scopes exceed original grant")

        now = int(time.time())
        new_access = f"void_at_{secrets.token_urlsafe(32)}"
        new_refresh = f"void_rt_{secrets.token_urlsafe(32)}"

        self.access_tokens[new_access] = AccessToken(
            token=new_access,
            client_id=client.client_id or refresh_token.client_id,
            scopes=granted_scopes,
            expires_at=now + ACCESS_TOKEN_TTL_SECONDS,
            resource=resource,
        )
        self.refresh_tokens[new_refresh] = RefreshToken(
            token=new_refresh,
            client_id=client.client_id or refresh_token.client_id,
            scopes=granted_scopes,
            expires_at=now + REFRESH_TOKEN_TTL_SECONDS,
        )
        self.refresh_resources[new_refresh] = resource
        self._save_state()
        logger.info("Rotated OAuth tokens for client_id=%s", client.client_id)

        return OAuthToken(
            access_token=new_access,
            token_type="Bearer",
            expires_in=ACCESS_TOKEN_TTL_SECONDS,
            scope=" ".join(granted_scopes),
            refresh_token=new_refresh,
        )

    async def load_access_token(self, token: str) -> AccessToken | None:
        stored = self.access_tokens.get(token)
        if not stored:
            return None
        if stored.expires_at is not None and stored.expires_at <= time.time():
            self.access_tokens.pop(token, None)
            self._save_state()
            return None
        return stored

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        changed = False
        if isinstance(token, AccessToken):
            changed = self.access_tokens.pop(token.token, None) is not None
        elif isinstance(token, RefreshToken):
            changed = self.refresh_tokens.pop(token.token, None) is not None
            self.refresh_resources.pop(token.token, None)
        if changed:
            self._save_state()
            logger.info("Revoked OAuth token for client_id=%s", token.client_id)


def _render_login_html(
    *,
    login_id: str,
    client_name: str,
    scopes: list[str],
    error: str = "",
) -> str:
    safe_id = html.escape(login_id, quote=True)
    safe_client = html.escape(client_name)
    safe_scopes = html.escape(", ".join(scopes) if scopes else DEFAULT_SCOPE)
    error_block = (
        f'<div class="error">{html.escape(error)}</div>' if error else ""
    )
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Authorize void-workspace</title>
  <style>
    body {{
      margin: 0; font-family: system-ui, -apple-system, sans-serif;
      background: #0d1117; color: #e6edf3;
      display: flex; align-items: center; justify-content: center; min-height: 100vh;
    }}
    .card {{
      width: 100%; max-width: 400px; padding: 28px; border-radius: 12px;
      background: #161b22; border: 1px solid #30363d; box-shadow: 0 12px 32px rgba(0,0,0,.45);
    }}
    h1 {{ margin: 0 0 8px; font-size: 1.25rem; }}
    p {{ margin: 0 0 16px; color: #8b949e; font-size: 0.92rem; line-height: 1.45; }}
    .meta {{
      background: #0d1117; border: 1px solid #30363d; border-radius: 8px;
      padding: 10px 12px; margin-bottom: 16px; font-size: 0.85rem;
    }}
    .meta div {{ margin: 4px 0; }}
    .meta span {{ color: #8b949e; }}
    label {{ display: block; font-size: 0.85rem; margin-bottom: 6px; color: #c9d1d9; }}
    input[type="password"] {{
      width: 100%; box-sizing: border-box; padding: 10px 12px; border-radius: 8px;
      border: 1px solid #30363d; background: #0d1117; color: #e6edf3; font-size: 1rem;
    }}
    button {{
      margin-top: 16px; width: 100%; padding: 10px 14px; border: 0; border-radius: 8px;
      background: #238636; color: #ffffff; font-size: 0.95rem; font-weight: 600; cursor: pointer;
    }}
    button:hover {{ background: #2ea043; }}
    .error {{
      margin-bottom: 14px; padding: 10px 12px; border-radius: 8px;
      background: rgba(248,81,73,.15); border: 1px solid #f85149; color: #ffa198; font-size: 0.88rem;
    }}
  </style>
</head>
<body>
  <div class="card">
    <h1>Authorize void-workspace</h1>
    <p>Enter your single-user passphrase to grant MCP access to <code>{html.escape(str(VOID_ROOT))}</code>.</p>
    <div class="meta">
      <div><span>Client:</span> {safe_client}</div>
      <div><span>Scopes:</span> {safe_scopes}</div>
    </div>
    {error_block}
    <form method="post" action="/login">
      <input type="hidden" name="id" value="{safe_id}" />
      <label for="passphrase">Passphrase</label>
      <input id="passphrase" name="passphrase" type="password" autocomplete="current-password" required autofocus />
      <button type="submit">Approve &amp; Continue</button>
    </form>
  </div>
</body>
</html>"""


def _safe_path(relative_path: str) -> Path:
    target = (VOID_ROOT / relative_path).resolve()
    if target != VOID_ROOT and VOID_ROOT not in target.parents:
        raise ToolError(f"Access denied: '{relative_path}' resolves outside {VOID_ROOT}")
    return target


def _clip(text: str, limit: int = MAX_OUTPUT) -> str:
    if len(text) <= limit:
        return text
    return f"...[truncated {len(text) - limit} chars]...\n{text[-limit:]}"


def get_workspace_info() -> dict:
    """Return host runtime details, workspace root path, and current git HEAD commit."""
    git_head = ""
    git_branch = ""
    try:
        git_head = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=VOID_ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        git_branch = subprocess.check_output(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=VOID_ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (subprocess.SubprocessError, FileNotFoundError):
        pass

    return {
        "hostname": socket.gethostname(),
        "system": platform.system(),
        "release": platform.release(),
        "python": platform.python_version(),
        "workspace_root": str(VOID_ROOT),
        "git_branch": git_branch,
        "git_head": git_head,
    }


def list_files(subdir: str = ".") -> list[str]:
    """List files and directories inside the project-void workspace."""
    target = _safe_path(subdir)
    if not target.is_dir():
        raise ToolError(f"Not a directory: {subdir}")
    logger.info("list_files path=%s", target)
    return sorted(f"{p.name}/" if p.is_dir() else p.name for p in target.iterdir())


def read_file(path: str) -> str:
    """Read a UTF-8 text file inside the project-void workspace."""
    target = _safe_path(path)
    if not target.is_file():
        raise ToolError(f"File not found: {path}")
    logger.info("read_file path=%s", target)
    return _clip(target.read_text(encoding="utf-8", errors="replace"))


def write_file(path: str, content: str, backup: bool = True) -> str:
    """Write text content to a file inside the workspace, optionally saving a .bak copy first."""
    target = _safe_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if backup and target.exists():
        target.with_name(f"{target.name}.bak").write_bytes(target.read_bytes())
    target.write_text(content, encoding="utf-8")
    logger.info("write_file path=%s bytes=%d backup=%s", target, len(content), backup)
    return f"Wrote {len(content)} bytes to {target.relative_to(VOID_ROOT)}"


def run_shell(command: str, subdir: str = ".", timeout: int = 60) -> dict:
    """Run a bash command inside the workspace directory and return exit code, stdout, and stderr."""
    cwd = _safe_path(subdir)
    if not cwd.is_dir():
        raise ToolError(f"Working directory does not exist: {subdir}")
    clamped_timeout = max(1, min(timeout, 300))
    logger.info("run_shell cwd=%s timeout=%ds cmd=%r", cwd, clamped_timeout, command)
    try:
        proc = subprocess.run(
            ["bash", "-lc", command],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=clamped_timeout,
        )
        return {
            "returncode": proc.returncode,
            "stdout": _clip(proc.stdout),
            "stderr": _clip(proc.stderr),
        }
    except subprocess.TimeoutExpired as exc:
        raise ToolError(f"Command timed out after {clamped_timeout}s: {exc}") from exc


def _build_allowed_hosts(
    host: str, port: int, public_hosts_csv: str, public_url: str = ""
) -> list[str]:
    hosts = [
        f"127.0.0.1:{port}",
        f"localhost:{port}",
        "127.0.0.1",
        "localhost",
    ]
    if host not in ("127.0.0.1", "localhost", "0.0.0.0"):
        hosts.extend([host, f"{host}:{port}"])
    if public_url:
        parsed = urlparse(public_url)
        if parsed.netloc:
            hosts.append(parsed.netloc)
        if parsed.hostname:
            hosts.append(parsed.hostname)
            hosts.append(f"{parsed.hostname}:*")
    for raw in public_hosts_csv.split(","):
        entry = raw.strip()
        if entry:
            hosts.append(entry)
            if ":" not in entry:
                hosts.append(f"{entry}:*")
    return list(dict.fromkeys(hosts))


def create_server(
    *,
    oauth_provider: SingleUserOAuthProvider | None = None,
    auth_settings: AuthSettings | None = None,
    tunnel_enabled: bool = False,
) -> MCPServer:
    server = MCPServer(
        "void-workspace",
        version="0.3.0",
        auth_server_provider=oauth_provider,
        auth=auth_settings,
    )

    server.tool(
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False)
    )(get_workspace_info)
    server.tool(
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False)
    )(list_files)
    server.tool(
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False)
    )(read_file)
    server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, open_world_hint=False
        )
    )(write_file)
    server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, open_world_hint=True
        )
    )(run_shell)

    @server.custom_route("/health", methods=["GET"])
    async def health(_request: Request) -> Response:
        return JSONResponse(
            {
                "status": "ok",
                "workspace_root": str(VOID_ROOT),
                "oauth_enabled": oauth_provider is not None,
                "tunnel_managed": tunnel_enabled,
            }
        )

    if oauth_provider is not None:
        @server.custom_route("/login", methods=["GET", "POST"])
        async def login(request: Request) -> Response:
            if request.method == "GET":
                login_id = request.query_params.get("id", "")
                pending = oauth_provider.get_pending_login(login_id)
                if not pending:
                    return HTMLResponse(
                        "<h3>Authorization request expired or invalid.</h3>"
                        "<p>Return to your MCP client and start the connection flow again.</p>",
                        status_code=400,
                    )
                return HTMLResponse(
                    _render_login_html(
                        login_id=login_id,
                        client_name=pending.client_name,
                        scopes=pending.params.scopes or [DEFAULT_SCOPE],
                    )
                )

            form = await request.form()
            login_id = str(form.get("id", ""))
            passphrase = str(form.get("passphrase", ""))
            pending = oauth_provider.get_pending_login(login_id)
            ok, result = oauth_provider.complete_login(login_id, passphrase)
            if ok:
                return RedirectResponse(url=result, status_code=302)

            return HTMLResponse(
                _render_login_html(
                    login_id=login_id,
                    client_name=pending.client_name if pending else "Unknown client",
                    scopes=(pending.params.scopes if pending and pending.params.scopes else [DEFAULT_SCOPE]),
                    error=result,
                ),
                status_code=401 if pending else 400,
            )

    return server


def main() -> None:
    global VOID_ROOT, OAUTH_STATE_PATH

    parser = argparse.ArgumentParser(description="project-void workspace MCP server")
    parser.add_argument(
        "--transport",
        choices=("streamable-http", "stdio"),
        default=os.environ.get("VOID_MCP_TRANSPORT", "streamable-http"),
        help="MCP transport mode (default: streamable-http)",
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("VOID_MCP_HOST", "127.0.0.1"),
        help="Bind host for streamable-http (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("VOID_MCP_PORT", "8000")),
        help="Bind port for streamable-http (default: 8000)",
    )
    parser.add_argument(
        "--root",
        default=None,
        help="Override workspace root directory",
    )
    parser.add_argument(
        "--public-url",
        default=os.environ.get("VOID_PUBLIC_URL", ""),
        help="Public HTTPS base URL (auto-detected from --tunnel-config when --with-tunnel is set)",
    )
    parser.add_argument(
        "--public-host",
        default=os.environ.get("VOID_PUBLIC_HOST", ""),
        help="Comma-separated extra hostnames/IPs for DNS-rebinding allowlist",
    )
    parser.add_argument(
        "--passphrase-file",
        default=os.environ.get("VOID_OAUTH_PASSPHRASE_FILE", ""),
        help=f"File containing OAuth passphrase (fallback: {DEFAULT_PASSPHRASE_FILE})",
    )
    parser.add_argument(
        "--oauth-state",
        default=None,
        help="Override OAuth state persistence file path",
    )
    parser.add_argument(
        "--with-tunnel",
        action="store_true",
        default=_parse_bool_env("VOID_WITH_TUNNEL"),
        help="Launch and manage `cloudflared` alongside the HTTP server (all-in-one mode)",
    )
    parser.add_argument(
        "--tunnel-name",
        default=os.environ.get("VOID_TUNNEL_NAME", "void-mcp"),
        help="Cloudflare named tunnel to run with --with-tunnel (default: void-mcp)",
    )
    parser.add_argument(
        "--tunnel-config",
        default=os.environ.get("VOID_TUNNEL_CONFIG", str(DEFAULT_TUNNEL_CONFIG)),
        help=f"Path to cloudflared config.yml (default: {DEFAULT_TUNNEL_CONFIG})",
    )
    args = parser.parse_args()

    if args.root:
        VOID_ROOT = Path(args.root).expanduser().resolve()
    if args.oauth_state:
        OAUTH_STATE_PATH = Path(args.oauth_state).expanduser().resolve()
    VOID_ROOT.mkdir(parents=True, exist_ok=True)

    logger.info("Starting void-workspace MCP server transport=%s root=%s", args.transport, VOID_ROOT)

    if args.transport == "stdio":
        server = create_server()
        server.run(transport="stdio")
        return

    tunnel_config = Path(args.tunnel_config).expanduser().resolve()
    public_url = args.public_url.strip().rstrip("/")
    tunnel: _CloudflaredTunnel | None = None

    if args.with_tunnel:
        cloudflared_bin = shutil.which("cloudflared")
        if not cloudflared_bin:
            logger.error("`cloudflared` binary not found in PATH; install cloudflared first.")
            sys.exit(2)
        if not tunnel_config.is_file():
            logger.error(
                "Cloudflare tunnel config not found at %s. Run ./bin/setup-void-tunnel.sh <domain> first.",
                tunnel_config,
            )
            sys.exit(2)
        if not public_url:
            detected_host = _extract_hostname_from_tunnel_config(tunnel_config)
            if not detected_host:
                logger.error(
                    "Could not auto-detect hostname from %s; pass --public-url or set VOID_PUBLIC_URL.",
                    tunnel_config,
                )
                sys.exit(2)
            public_url = f"https://{detected_host}"
            logger.info("Auto-detected VOID_PUBLIC_URL=%s from %s", public_url, tunnel_config)
        tunnel = _CloudflaredTunnel(
            binary=cloudflared_bin,
            config_path=tunnel_config,
            tunnel_name=args.tunnel_name,
        )

    passphrase = _resolve_passphrase(
        args.passphrase_file,
        allow_default_file=bool(args.with_tunnel or public_url),
    )

    oauth_provider: SingleUserOAuthProvider | None = None
    auth_settings: AuthSettings | None = None

    if public_url or passphrase or args.with_tunnel:
        if not public_url:
            logger.error("VOID_OAUTH_PASSPHRASE is set, but VOID_PUBLIC_URL (--public-url) is missing.")
            sys.exit(2)
        if not passphrase:
            logger.error(
                "Refusing to start with VOID_PUBLIC_URL=%s without VOID_OAUTH_PASSPHRASE "
                "(or %s) set.",
                public_url,
                DEFAULT_PASSPHRASE_FILE,
            )
            sys.exit(2)
        parsed = urlparse(public_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            logger.error("Invalid VOID_PUBLIC_URL: %r (expected https://<tunnel-hostname>)", public_url)
            sys.exit(2)

        resource_url = f"{public_url}/mcp"
        oauth_provider = SingleUserOAuthProvider(
            issuer_url=public_url,
            resource_server_url=resource_url,
            passphrase=passphrase,
            state_path=OAUTH_STATE_PATH,
        )
        auth_settings = AuthSettings(
            issuer_url=AnyHttpUrl(public_url),
            resource_server_url=AnyHttpUrl(resource_url),
            client_registration_options=ClientRegistrationOptions(
                enabled=True,
                valid_scopes=[DEFAULT_SCOPE],
                default_scopes=[DEFAULT_SCOPE],
            ),
            revocation_options=RevocationOptions(enabled=True),
            required_scopes=[DEFAULT_SCOPE],
        )
        logger.info(
            "Self-hosted OAuth 2.1 enabled issuer=%s resource=%s state=%s",
            public_url,
            resource_url,
            OAUTH_STATE_PATH,
        )
    else:
        logger.warning(
            "HTTP mode running WITHOUT OAuth 2.1 (set VOID_PUBLIC_URL and VOID_OAUTH_PASSPHRASE before tunneling)."
        )

    allowed_hosts = _build_allowed_hosts(args.host, args.port, args.public_host, public_url)
    server = create_server(
        oauth_provider=oauth_provider,
        auth_settings=auth_settings,
        tunnel_enabled=tunnel is not None,
    )

    if tunnel is not None:
        atexit.register(tunnel.stop)
        tunnel.start(args.host, args.port)

    try:
        server.run(
            transport="streamable-http",
            host=args.host,
            port=args.port,
            stateless_http=True,
            json_response=True,
            transport_security=TransportSecuritySettings(
                enable_dns_rebinding_protection=True,
                allowed_hosts=allowed_hosts,
            ),
        )
    finally:
        if tunnel is not None:
            tunnel.stop()


if __name__ == "__main__":
    main()
