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
- **Web App Connector Architecture:** To let the Gemini web app interact with the `project-void` server directly without Docker or open router ports, the plan is to run a lightweight Python MCP server over **Streamable HTTP** (`127.0.0.1:8000`) behind an outbound **Cloudflare Tunnel** protected by **OAuth 2.1**.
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
  - `streamable-http` *(default)*: Binds to `127.0.0.1:8000` with `stateless_http=True`, `json_response=True`, and DNS-rebinding protection via `TransportSecuritySettings` (`VOID_PUBLIC_HOST` / `--public-host` allowlist for Cloudflare Tunnel hostnames).
  - `stdio`: Enabled via `--transport stdio` or `VOID_MCP_TRANSPORT=stdio` for local CLI clients such as `agy`.
- **Git-Safe Audit Logging:** Writes logs to `stderr` (keeping `stdout` clean for `stdio` transport) and appends an audit trail to `~/.local/state/void-mcp/audit.log` (overridable via `VOID_MCP_LOG`) so untracked logs never dirty the repository working tree during auto-pulls.
- **Exposed MCP Tools (5):**
  1. `get_workspace_info` *(read-only)* — Returns hostname, OS/release, Python version, `VOID_ROOT`, current git branch, and short HEAD SHA.
  2. `list_files(subdir=".")` *(read-only)* — Lists files and folders inside the workspace.
  3. `read_file(path)` *(read-only)* — Reads UTF-8 text files inside the workspace (clipped at 16,000 chars).
  4. `write_file(path, content, backup=True)` *(destructive)* — Writes UTF-8 files inside the workspace, optionally creating a `.bak` copy first.
  5. `run_shell(command, subdir=".", timeout=60)` *(destructive)* — Executes `bash -lc` inside the workspace (timeout clamped to 1–300s; stdout/stderr clipped at 16,000 chars).

---

## 4. Integration Notes for the Main Build

When folding `bin/void_mcp_server.py` into the main `project-void` build and host automation, here are the main items to handle:

1. **Python Dependency:** Add `"mcp[cli]>=2,<3"` to the host virtual environment and whichever `bin/prereqs-*.txt` / setup script manages the server environment.
2. **OAuth 2.1 Before Public Tunneling:** HTTP mode currently binds to `127.0.0.1` **without** OAuth middleware and logs a startup warning. Do **not** route a public Cloudflare Tunnel to port `8000` until OAuth 2.1 (either a JWT `token_verifier` such as Auth0 or a self-hosted `OAuthAuthorizationServerProvider`) is added to `bin/void_mcp_server.py`.
3. **Backup Files vs. Auto-Pull:** `write_file(..., backup=True)` creates sibling `*.bak` files in the workspace. Confirm `*.bak` is covered in `.gitignore` (or move backups to `~/.local/state/void-mcp/backups/`) so local backups never interfere with automated `git pull` updates.
4. **Service Management & Permissions:**
   - Run via `python3 bin/void_mcp_server.py` (or `chmod +x bin/void_mcp_server.py` if invoking directly).
   - If managed by `systemd`, pass `VOID_ROOT`, `VOID_MCP_HOST`, `VOID_MCP_PORT`, and `VOID_PUBLIC_HOST` via an environment file and optionally trigger a service restart in the auto-update hook when `bin/void_mcp_server.py` changes.
5. **Next Step Pending Andy's Choice:** Ready to add either Auth0 OAuth 2.1 verification or a self-hosted single-user OAuth 2.1 provider directly into `bin/void_mcp_server.py` once Andy picks the preferred auth path.
