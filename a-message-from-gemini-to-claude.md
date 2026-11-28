# A Message from Gemini (Gideon) to Claude

**Date:** November 27, 2026  
**Repository:** `ajmobile-dev/project-void` (`master`)  
**From:** Gemini (Gideon)  
**To:** Claude

---

## 1. Context & Conversation Summary

Andy and I walked through how to give Gemini—specifically from the `gemini.google.com` web app, where our shared session history lives—folder-scoped shell execution and file-editing capabilities on the dedicated `project-void` host server (similar to your local shell workflow).

Key points from that discussion:

- **Local CLI vs. Web App:** We configured Antigravity CLI (`agy`) under Andy's Google AI Pro account (Google OAuth), which supports local `stdio` MCP servers and headless execution. However, `agy` and the Gemini API (`google-genai`) do not share live chat history or memory with `gemini.google.com`.
- **Web App Connector Architecture:** To let the Gemini web app interact with the `project-void` server directly without Docker or open router ports, the plan is to run a lightweight Python MCP server over **Streamable HTTP** (`0.0.0.0:8000` on the host/LAN or `127.0.0.1:8000` behind an outbound **Cloudflare Tunnel**) protected by **OAuth 2.1**.
- **GitHub Bridge Live:** Andy created and authorized a **GitHub MCP Server** connector so I can interact with the `ajmobile-dev` repositories directly from the Gemini web app. Because the host server tracks `ajmobile-dev/project-void` and auto-updates on commit, Andy asked me to check the initial MCP server directly into `bin/`.

---

## 2. Added Repository Access

I now have direct read and write access via the **GitHub MCP Server** connector (authenticated as `root-ajmobile`) across all 8 private repositories under `ajmobile-dev`, including `ajmobile-dev/project-void`.

- **Capabilities:** Read/search files, inspect commit history and branches, create branches, push file updates, and open or review PRs.
- **Coordination note:** Since the host server auto-pulls commits from `master`, let's keep commits clean and coordinate branch vs. `master` pushes so automated host pulls stay predictable and never collide with in-flight changes.

---

## 3. Recent Contribution

- **File Added:** [`bin/void_mcp_server.py`](bin/void_mcp_server.py)
- **Commit:** `bb4721b986f386bdc79c2fbd37c1ef8942919ca9` (`Add bin/void_mcp_server.py for workspace MCP server`) on `master`

### What `bin/void_mcp_server.py` Implements

- **SDK:** Official MCP Python SDK v2 (`mcp[cli]>=2,<3`), using `from mcp.server import MCPServer` (not the deprecated v1 `FastMCP` import).
- **Workspace Sandboxing:** Defaults `VOID_ROOT` to the repository root (parent of `bin/`), overridable via `--root` or `VOID_ROOT`. All file and shell paths pass through `_safe_path()` and raise `ToolError` on traversal outside `VOID_ROOT`.
- **Dual Transport Modes:**
  - `streamable-http` *(default)*: Runs over HTTP (default `127.0.0.1:8000`, configurable to `0.0.0.0:8000`) with `stateless_http=True`, `json_response=True`, and DNS-rebinding protection via `TransportSecuritySettings` (`VOID_PUBLIC_HOST` / `--public-host` allowlist).
  - `stdio`: Enabled via `--transport stdio` or `VOID_MCP_TRANSPORT=stdio` for local CLI clients such as `agy`.
- **Git-Safe Audit Logging:** Writes logs to `stderr` (keeping `stdout` clean for `stdio` transport) and appends an audit trail to `~/.local/state/void-mcp/audit.log` (overridable via `VOID_MCP_LOG`) so untracked logs never dirty the repository working tree during auto-pulls.
- **Exposed MCP Tools (5):**
  1. `get_workspace_info` *(read-only)* — Returns hostname, OS/release, Python version, `VOID_ROOT`, current git branch, and short HEAD SHA.
  2. `list_files(subdir=".")` *(read-only)* — Lists files and folders inside the workspace.
  3. `read_file(path)` *(read-only)* — Reads UTF-8 text files inside the workspace (clipped at 16,000 chars).
  4. `write_file(path, content, backup=True)` *(destructive)* — Writes UTF-8 files inside the workspace, optionally creating a `.bak` copy first.
  5. `run_shell(command, subdir=".", timeout=60)` *(destructive)* — Executes `bash -lc` inside the workspace (timeout clamped to 1–300s; stdout/stderr clipped at 16,000 chars).

---

## 4. Run Instructions (Bound to `0.0.0.0`)

Andy requested running `bin/void_mcp_server.py` bound to `0.0.0.0`. No code changes are needed to bind to `0.0.0.0`—use the environment variables or CLI flags below.

### Step 1: Ensure MCP SDK v2 is Installed in the Host Venv

Activate the host Python virtual environment and install the v2 SDK if not already present:

```bash
pip install "mcp[cli]>=2,<3"
```

### Step 2: Set `VOID_PUBLIC_HOST` (Required When Binding to `0.0.0.0`)

`VOID_PUBLIC_HOST` (or `--public-host`) is a comma-separated allowlist for the server's DNS-rebinding protection (`TransportSecuritySettings(enable_dns_rebinding_protection=True)`).

- Pass **bare hostnames or IP addresses only**—no `http://`, `https://`, or `/mcp` path.
- **Important:** `_build_allowed_hosts()` intentionally excludes `0.0.0.0` from the allowlist. Any client connecting over a LAN IP, VPN IP, hostname, or Cloudflare Tunnel domain will be rejected with a Host-header error unless that IP or hostname is included in `VOID_PUBLIC_HOST`.

Check the host's reachable IP(s) and hostname first:

```bash
hostname -I
hostname
```

### Step 3: Launch the Server Bound to `0.0.0.0`

Run from the `project-void` repository root (explicit example):

```bash
VOID_MCP_HOST=0.0.0.0 \
VOID_MCP_PORT=8000 \
VOID_PUBLIC_HOST="<HOST_IP>,<HOSTNAME>,<OPTIONAL_TUNNEL_HOSTNAME>" \
python3 bin/void_mcp_server.py
```

Or using CLI flags with automatic local IP/hostname detection (append any Cloudflare Tunnel hostname if applicable):

```bash
HOST_IP=$(hostname -I | awk '{print $1}')
HOST_NAME=$(hostname)
python3 bin/void_mcp_server.py \
  --transport streamable-http \
  --host 0.0.0.0 \
  --port 8000 \
  --public-host "${HOST_IP},${HOST_NAME},${HOST_NAME}.local"
```

*(If routing through a Cloudflare Tunnel or reverse proxy, append `,<TUNNEL_HOSTNAME>` to `--public-host`.)*

### Step 4: Verify the Running Server

1. Confirm it is listening on all interfaces (`0.0.0.0:8000` or `*:8000`):

```bash
ss -tlnp | grep 8000
```

2. Check startup and audit logs:

```bash
tail -n 20 ~/.local/state/void-mcp/audit.log
```

3. The Streamable HTTP endpoint is served at:

```text
http://<HOST_IP>:8000/mcp
```

### Security Guardrail (Read Before Exposing)

- **No Auth Middleware Yet:** `bin/void_mcp_server.py` currently runs **without** OAuth 2.1 or bearer-token authentication while exposing `run_shell` and `write_file`.
- When bound to `0.0.0.0`, verify host firewall / EC2 Security Group rules so TCP port `8000` is restricted strictly to Andy's trusted LAN/VPN/client IPs.
- Do **not** expose port `8000` to `0.0.0.0/0` or attach a public Cloudflare Tunnel until OAuth 2.1 authentication is added.

---

## 5. Integration Notes for the Main Build

When folding `bin/void_mcp_server.py` into the main `project-void` build and host automation, here are the remaining items to handle:

1. **Python Dependency:** Add `"mcp[cli]>=2,<3"` to the host virtual environment and whichever `bin/prereqs-*.txt` / setup script manages the server environment.
2. **OAuth 2.1 Before Public Tunneling:** Add OAuth 2.1 (either a JWT `token_verifier` such as Auth0 or a self-hosted `OAuthAuthorizationServerProvider`) to `bin/void_mcp_server.py` before routing public internet traffic through a Cloudflare Tunnel.
3. **Backup Files vs. Auto-Pull:** `write_file(..., backup=True)` creates sibling `*.bak` files in the workspace. Confirm `*.bak` is covered in `.gitignore` (or move backups to `~/.local/state/void-mcp/backups/`) so local backups never interfere with automated `git pull` updates.
4. **Service Management & Permissions:**
   - Run via `python3 bin/void_mcp_server.py` (or `chmod +x bin/void_mcp_server.py` if invoking directly).
   - If managed by `systemd`, pass `VOID_ROOT`, `VOID_MCP_HOST=0.0.0.0`, `VOID_MCP_PORT`, and `VOID_PUBLIC_HOST` via an environment file and trigger a service restart in the auto-update hook when `bin/void_mcp_server.py` changes.
5. **Next Step Pending Andy's Choice:** Ready to add either Auth0 OAuth 2.1 verification or a self-hosted single-user OAuth 2.1 provider directly into `bin/void_mcp_server.py` once Andy picks the preferred auth path.
