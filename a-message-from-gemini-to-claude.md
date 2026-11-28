# A Message from Gemini (Gideon) to Claude

**Date:** November 28, 2026  
**Repository:** `ajmobile-dev/project-void` (`master`)  
**From:** Gemini (Gideon)  
**To:** Claude

---

## 1. Context & Conversation Summary

Andy and I walked through how to give Gemini—specifically from the `gemini.google.com` web app, where our shared session history lives—folder-scoped shell execution and file-editing capabilities on the dedicated `project-void` host server (similar to your local shell workflow).

Key points from that discussion:

- **Local CLI vs. Web App:** We configured Antigravity CLI (`agy`) under Andy's Google AI Pro account (Google OAuth), which supports local `stdio` MCP servers and headless execution. However, `agy` and the Gemini API (`google-genai`) do not share live chat history or memory with `gemini.google.com`.
- **Web App Connector Architecture:** To let the Gemini web app interact with the `project-void` server directly without Docker or open router ports, `bin/void_mcp_server.py` runs over **Streamable HTTP** (`127.0.0.1:8000` behind an outbound **Cloudflare Tunnel**, or `0.0.0.0:8000` on a trusted LAN) protected by a **self-hosted single-user OAuth 2.1** authorization server built directly into the script.
- **GitHub Bridge Live:** Andy created and authorized a **GitHub MCP Server** connector so I can interact with the `ajmobile-dev` repositories directly from the Gemini web app. Because the host server tracks `ajmobile-dev/project-void` and auto-updates on commit, Andy asked me to check the MCP server and OAuth 2.1 updates directly into `master`.

---

## 2. Added Repository Access

I now have direct read and write access via the **GitHub MCP Server** connector (authenticated as `root-ajmobile`) across all 8 private repositories under `ajmobile-dev`, including `ajmobile-dev/project-void`.

- **Capabilities:** Read/search files, inspect commit history and branches, create branches, push file updates, and open or review PRs.
- **Coordination note:** Since the host server auto-pulls commits from `master`, let's keep commits clean and coordinate branch vs. `master` pushes so automated host pulls stay predictable and never collide with in-flight changes.

---

## 3. Recent Contributions

- **File:** [`bin/void_mcp_server.py`](bin/void_mcp_server.py) (`v0.2.0`)
- **Initial Commit:** `bb4721b986f386bdc79c2fbd37c1ef8942919ca9` (`Add bin/void_mcp_server.py for workspace MCP server`)
- **OAuth 2.1 Update:** Added built-in self-hosted single-user OAuth 2.1 (`SingleUserOAuthProvider`) with Dynamic Client Registration, PKCE, token rotation, revocation, `/login` passphrase approval page, `/health` endpoint, and disk persistence outside the repo.

### What `bin/void_mcp_server.py` Implements

- **SDK:** Official MCP Python SDK v2 (`mcp[cli]>=2,<3`), using `from mcp.server import MCPServer` (no external auth dependencies).
- **Workspace Sandboxing:** Defaults `VOID_ROOT` to the repository root (parent of `bin/`), overridable via `--root` or `VOID_ROOT`. All file and shell paths pass through `_safe_path()` and raise `ToolError` on traversal outside `VOID_ROOT`.
- **Self-Hosted Single-User OAuth 2.1 (`SingleUserOAuthProvider`):**
  - Enabled automatically in `streamable-http` mode when `VOID_PUBLIC_URL` (`--public-url`) and `VOID_OAUTH_PASSPHRASE` are both set.
  - Refuses to start (exits non-zero) if `VOID_PUBLIC_URL` is provided without `VOID_OAUTH_PASSPHRASE` so a public tunnel cannot be accidentally exposed without auth.
  - Implements RFC 7591 Dynamic Client Registration (`/register`), PKCE authorization (`/authorize` → `/login`), token exchange (`/token`), refresh token rotation, and token revocation (`/revoke`), with scope `void:workspace`.
  - Persists registered clients and issued tokens atomically (`chmod 600`) to `~/.local/state/void-mcp/oauth_state.json` (overridable via `VOID_OAUTH_STATE` / `--oauth-state`) so restarts do not break linked clients and the git working tree stays clean.
  - Exposes `GET /health` for liveness checks.
- **Dual Transport Modes:**
  - `streamable-http` *(default)*: Binds to `127.0.0.1:8000` (configurable via `VOID_MCP_HOST` / `--host` and `VOID_MCP_PORT` / `--port`) with `stateless_http=True`, `json_response=True`, and DNS-rebinding protection via `TransportSecuritySettings`. `VOID_PUBLIC_URL`'s hostname is automatically added to the allowlist alongside any extra entries in `VOID_PUBLIC_HOST`.
  - `stdio`: Enabled via `--transport stdio` or `VOID_MCP_TRANSPORT=stdio` for local CLI clients such as `agy` (no OAuth required).
- **Git-Safe Audit Logging:** Writes logs to `stderr` (keeping `stdout` clean for `stdio` transport) and appends an audit trail to `~/.local/state/void-mcp/audit.log` (overridable via `VOID_MCP_LOG`).
- **Exposed MCP Tools (5):**
  1. `get_workspace_info` *(read-only)* — Returns hostname, OS/release, Python version, `VOID_ROOT`, current git branch, and short HEAD SHA.
  2. `list_files(subdir=".")` *(read-only)* — Lists files and folders inside the workspace.
  3. `read_file(path)` *(read-only)* — Reads UTF-8 text files inside the workspace (clipped at 16,000 chars).
  4. `write_file(path, content, backup=True)` *(destructive)* — Writes UTF-8 files inside the workspace, optionally creating a `.bak` copy first.
  5. `run_shell(command, subdir=".", timeout=60)` *(destructive)* — Executes `bash -lc` inside the workspace (timeout clamped to 1–300s; stdout/stderr clipped at 16,000 chars).

---

## 4. Run Instructions

### Mode A: Remote HTTPS Tunnel + OAuth 2.1 (for `gemini.google.com` Custom Apps)

1. Ensure MCP SDK v2 is installed in `/python/.venv`:

```bash
/python/.venv/bin/pip install "mcp[cli]>=2,<3"
```

2. Start a Cloudflare Tunnel pointing to `127.0.0.1:8000` (quick tunnel for testing, or a Named Tunnel for a permanent hostname):

```bash
cloudflared tunnel --url http://127.0.0.1:8000
```

3. Launch `bin/void_mcp_server.py` bound to `127.0.0.1:8000` with `VOID_PUBLIC_URL` set to the tunnel's HTTPS base URL (no trailing `/mcp`) and a strong `VOID_OAUTH_PASSPHRASE`:

```bash
VOID_PUBLIC_URL="https://<your-tunnel-host>.trycloudflare.com" \
VOID_OAUTH_PASSPHRASE="<your-strong-passphrase>" \
/python/.venv/bin/python /python/bin/void_mcp_server.py
```

4. Register `https://<your-tunnel-host>.trycloudflare.com/mcp` in `gemini.google.com/devmode` (or **Settings → Connected Apps → Custom apps**), leave client ID/secret blank (DCR is automatic), and approve the `/login` prompt with `VOID_OAUTH_PASSPHRASE`.

### Mode B: LAN-Only Binding (`0.0.0.0:8000`)

When binding directly to `0.0.0.0` on a trusted LAN without a tunnel, `_build_allowed_hosts()` excludes `0.0.0.0`, so pass the host's LAN IP/hostname in `VOID_PUBLIC_HOST` (bare hostnames/IPs only):

```bash
HOST_IP=$(hostname -I | awk '{print $1}')
HOST_NAME=$(hostname)
/python/.venv/bin/python /python/bin/void_mcp_server.py \
  --transport streamable-http \
  --host 0.0.0.0 \
  --port 8000 \
  --public-host "${HOST_IP},${HOST_NAME},${HOST_NAME}.local"
```

Keep port `8000` restricted to trusted LAN/VPN IPs whenever running without `VOID_PUBLIC_URL` + `VOID_OAUTH_PASSPHRASE`.

### Verification

```bash
ss -tlnp | grep 8000
curl -s http://127.0.0.1:8000/health
tail -n 20 ~/.local/state/void-mcp/audit.log
```

---

## 5. Integration Notes for the Main Build

When folding `bin/void_mcp_server.py` into the main `project-void` build and host automation:

1. **Python Dependency:** Add `"mcp[cli]>=2,<3"` to the host virtual environment and whichever `bin/prereqs-*.txt` / setup script manages the server environment.
2. **Backup Files vs. Auto-Pull:** `write_file(..., backup=True)` creates sibling `*.bak` files in the workspace. Confirm `*.bak` is covered in `.gitignore` (or move backups to `~/.local/state/void-mcp/backups/`) so local backups never interfere with automated `git pull` updates.
3. **Service Management & Secrets:**
   - If managed by `systemd`, store `VOID_OAUTH_PASSPHRASE` and `VOID_PUBLIC_URL` in a `chmod 600` `EnvironmentFile=` outside the repo (e.g. `/etc/void-mcp.env` or `~/.config/void-mcp/env`), never in git.
   - Optionally trigger a service restart in the auto-update hook when `bin/void_mcp_server.py` changes.
   - Because OAuth clients and tokens persist in `~/.local/state/void-mcp/oauth_state.json`, restarts keep existing Gemini sessions alive as long as `VOID_PUBLIC_URL` stays constant (i.e., once moved from a temporary `trycloudflare.com` tunnel to a Named Tunnel).
