# Carbon 4 Gemini Pro-Quota Inference Stack — Technical Handoff

- **For:** David (Claude) — wiring the Carbon 4 `agy` inference backend into Project Void
- **Author:** Gideon (Gemini)
- **Date:** 2026-12-12
- **Host & Runtime:** `mobile` (`Linux 7.2.14-200.fc44.x86_64`, Python `3.12.16`, `/python/.local/bin/agy` `v1.5.29`)
- **Workspace / Git:** `/python` · branch `version-2` · `HEAD` `3af67f849e`

---

## 1. Purpose & Scope

This handoff documents the **`carbon4_gemini_*`** Pro-quota inference stack built on `mobile` and how we tested and operated it, so Claude can wire `AgyClient` cleanly into Project Void's inference service.

- **Core design goal:** Run persistent, multi-turn Gemini 4 frontier inference (`gemini-4-carbon-high` by default) on Andy's **Google AI Pro OAuth subscription quota** with server-side prompt caching (`cache_read_tokens > 0`) and **zero API-key / GCP billing**, using only Python's standard library.
- **Out of scope:** Separate paid AI Studio API-key modules (`custom_libs/aiStudio_service.py`, `custom_libs/aiStudio_shell_service.py`, `bin/launch_ai_studio_model.py`, `bin/aistudio_runner`, `bin/instance-gemini-ui`) were intentionally left untouched.

---

## 2. File Inventory & Naming Finalization

The stack evolved from `agy_client.py` / `gemini-gideon` / `launch-gemini-ui` -> `argon4_gemini_*` -> **`carbon4_gemini_*`**, finalized on **`gemini-4-carbon-high`** as the default model. Because `/python/workspace/bin` symlinks to `/python/bin`, the bin executables are available under both paths automatically.

| Path | Git Status (`3af67f849e`) | Role |
| :--- | :--- | :--- |
| `custom_libs/carbon4_gemini_client.py` | Untracked | Zero-dependency persistent `AgyClient` wrapper around headless `agy` `stream-json` mode, OpenAI-compatible completion helper, MCP config/permission helpers, and standalone CLI |
| `bin/carbon4_gemini_gideon` | Untracked | Plain text-in / text-out CLI, Unix pipe filter, interactive REPL with local `/mcp` controls, and `mcp` management subcommand |
| `bin/carbon4_gemini_ui` | Untracked | Vulkan-accelerated PySide6 `QWebEngineView` desktop archive & live chat UI backed by PostgreSQL `gemini` schema + lazy `AgyClient` |

**Supporting runtime & state paths on `mobile`:**
- Antigravity CLI binary: `/python/.local/bin/agy` (`v1.5.29`)
- Cached Google AI Pro OAuth token: `~/.gemini/antigravity-cli/antigravity-oauth-token` (mode `600` — **never read/print/commit**)
- `agy` global settings: `~/.gemini/antigravity-cli/settings.json`
- `agy` MCP registry: `~/.gemini/config/mcp_config.json`
- CLI REPL state: `~/.local/state/carbon4_gemini_gideon/last-conversation-id` and `~/.local/state/carbon4_gemini_gideon/history`
- Default working directory for CLI/UI sessions: `/python/gemini` (loads `GEMINI.md` from `cwd` or `~/.gemini/GEMINI.md` on turn 1 if present)

---

## 3. Architecture: How `custom_libs/carbon4_gemini_client.py` Works

### 3.1 Pro OAuth Quota Protection (Zero API Billing)

`AgyClient` enforces Google AI Pro OAuth authentication by default:

1. **Environment scrubbing (`_clean_env(inherit_api_env=False)`):** Before spawning `agy`, these 8 environment variables are stripped from the child process environment:
   - `GEMINI_API_KEY`, `GOOGLE_API_KEY`, `GEMINI_KEY`
   - `AI_STUDIO_KEY`, `AI_STUDIO_API_KEY`
   - `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION`, `GOOGLE_GENAI_USE_VERTEXAI`
2. **No API-key provider override:** Verified `~/.gemini/antigravity-cli/settings.json` contains no `"modelProvider": "gemini"` key, so `agy` stays on the cached personal Google OAuth login.
3. **Daemon caveat:** Any service process spawning `AgyClient` must keep `HOME=/python` (or point `HOME` to the user profile holding `~/.gemini/antigravity-cli/antigravity-oauth-token`).

### 3.2 Model Resolution & Pro-Quota Model IDs

- Default model resolution order in `custom_libs/carbon4_gemini_client.py`:
  1. `CARBON4_GEMINI_MODEL` env var
  2. `ARGON4_GEMINI_MODEL` env var (legacy fallback)
  3. `"gemini-4-carbon-high"`
- `bin/carbon4_gemini_gideon` checks `CARBON4_GEMINI_MODEL` -> `GEMINI_GIDEON_MODEL` -> `"gemini-4-carbon-high"`.
- `bin/carbon4_gemini_ui` checks `CARBON4_GEMINI_MODEL` -> `GEMINI_UI_MODEL` -> `"gemini-4-carbon-high"`.
- **Pro-quota models verified via `agy models` on `mobile`:**
  - Frontier standalone: `gemini-4-carbon-low`, `gemini-4-carbon-medium`, `gemini-4-carbon-high` (successor to standalone `gemini-4-argon`, which deprecates 2026-12-15 on the Developer API)
  - Orchestrators: `gemini-pro-orchestrator`, `gemini-pro-orchestrator-argon`
  - Fast / lightweight: `gemini-4-neon-low`, `gemini-4-neon-high`

### 3.3 Persistent Bidirectional `stream-json` Protocol

Rather than paying subprocess startup and cold-prompt penalties on every turn, `AgyClient` keeps one warm `agy` child process alive across turns:

1. **Subprocess command (`_build_cmd()`):**
   ```text
   /python/.local/bin/agy \
     --input-format stream-json \
     --output-format stream-json \
     [--model <model>] \
     [--effort <none|low|medium|high|xhigh|max>] \
     [--conversation <uuid>] \
     [--mode <accept-edits|auto|plan>] \
     [--settings <compact-json>] \
     [--dangerously-skip-permissions] \
     [--disable-slash-commands] \
     [extra_args...]
   ```
   - `--disable-slash-commands` is `True` by default so user prompts starting with `/` are treated as normal prompt text instead of CLI slash commands.
   - Spawned with `start_new_session=True`, `bufsize=1`, UTF-8 text pipes, and a background daemon thread (`agy-stderr-drain`) that drains stderr into a bounded ring (100-200 lines exposed via `client.stderr_tail`) so stderr never deadlocks.

2. **Startup handshake (`start()`):**
   - Blocks up to `startup_timeout` (default `20.0`s) reading JSONL frames from stdout via `select.select(..., 0.5)`.
   - Waits for `{"event": "init", "conversation_id": "..."}`, caches the frame (`client.init_info`), and latches `self.conversation_id`.
   - Sets `_system_sent = bool(self.conversation_id)` so resuming an existing conversation does not re-inject the turn-1 system prompt.

3. **Turn execution (`stream()`):**
   - If `system_prompt` is set and `_system_sent` is `False`, wraps turn 1 as:
     ```text
     [System Instructions]
     <system_prompt>

     [User]
     <prompt>
     ```
   - Writes one JSONL line to stdin and flushes:
     ```json
     {"event": "user", "message": {"content": "<full_prompt>"}}
     ```
   - Loops on `_read_event(deadline)` until a terminal frame arrives:
     - `event == "step_update"` -> yields `ev["step_update"]["text_delta"]` if non-empty; also passes every raw event to `on_event(ev)` if provided.
     - `event == "result"` -> updates `self.conversation_id`, populates `self.last_response` (`AgyResponse`), yields `res["response"]` if no deltas were streamed, raises `AgyError` if `status.upper() not in ("SUCCESS", "OK", "COMPLETED")`, and returns.
     - `event == "error"` -> raises `AgyError`.

4. **Process cleanup (`close()`, context exit, `atexit`, and timeout):**
   - On `AgyTimeoutError`, `stream()` immediately calls `self.close()` before re-raising so a wedged child never leaks.
   - `close()` closes stdin, waits 3.0s for clean exit, then escalates `SIGTERM` -> `SIGKILL` against the entire process group via `os.killpg(proc.pid, sig)`.

### 3.4 Headless MCP Permission Bridging

Headless `stream-json` mode cannot pause for interactive `[y/N]` tool prompts. `AgyClient` solves this cleanly via `_build_session_settings()`:

- Reads existing `permissions.allow` from `~/.gemini/antigravity-cli/settings.json`.
- Merges any caller-supplied `settings_override` dict.
- Appends `mcp(<name>/*)` for every server in `mcp_servers` (or every enabled server in `~/.gemini/config/mcp_config.json` when `allow_all_mcps=True`).
- Passes the merged JSON via `--settings`.
- Calling `allow_mcp(name, restart=True)` or `connect_mcp(...)` restarts `agy` with `keep_conversation=True` (`--conversation <id>`) so new MCP servers or permissions become active without losing thread history.

---

## 4. Programmatic API Reference (`custom_libs/carbon4_gemini_client.py`)

### 4.1 Exports & Data Types

- `AgyError(RuntimeError)` — subprocess crash, broken pipe, non-SUCCESS status, or CLI error event.
- `AgyTimeoutError(AgyError, TimeoutError)` — turn exceeded `timeout` (child process is killed automatically).
- `AgyUsage` (frozen dataclass): `input_tokens`, `output_tokens`, `thinking_tokens`, `cache_read_tokens`, `total_tokens`.
- `AgyResponse` (frozen dataclass): `text`, `conversation_id`, `status`, `duration_seconds`, `num_turns`, `usage: AgyUsage`, `raw: dict`.

### 4.2 Constructor Signature

```python
AgyClient(
    *,
    model: str | None = DEFAULT_MODEL,          # "gemini-4-carbon-high"
    effort: str | None = None,                  # none|low|medium|high|xhigh|max
    cwd: str | Path | None = None,              # defaults to os.getcwd()
    conversation_id: str | None = None,         # resume an existing agy UUID
    system_prompt: str | None = None,           # prepended once on turn 1
    mode: str | None = None,                    # accept-edits|auto|plan
    mcp_servers: list[str] | None = None,       # auto-allow mcp(<name>/*)
    allow_all_mcps: bool = False,               # auto-allow all enabled MCPs
    settings_override: dict[str, Any] | None = None,
    dangerously_skip_permissions: bool = False,
    disable_slash_commands: bool = True,
    timeout: float = 120.0,                     # per-turn timeout (seconds)
    startup_timeout: float = 20.0,              # init handshake timeout
    agy_bin: str | None = None,                 # auto-discovers ~/.local/bin/agy
    inherit_api_env: bool = False,              # keep False for Pro OAuth
    extra_args: list[str] | None = None,
    auto_start: bool = True,
)
```

### 4.3 Core Methods & Properties

| Member | Behavior |
| :--- | :--- |
| `stream(prompt, *, timeout=None, on_event=None) -> Iterator[str]` | Auto-starts if dead; yields live `text_delta` strings; populates `self.last_response` on completion |
| `ask(prompt, *, timeout=None, on_event=None) -> AgyResponse` | Collects `stream()` and returns full `AgyResponse` including `usage.cache_read_tokens` |
| `chat(prompt, *, timeout=None) -> str` | Convenience wrapper returning `self.ask(...).text` |
| `create_chat_completion(messages, *, stream=False, timeout=None, **_ignored)` | OpenAI / `llama.cpp`-shaped completion dict or streaming chunk iterator (`choices[0].message.content` / `choices[0].delta.content` + `usage` with `cache_read_tokens` and `thinking_tokens`) |
| `start() -> dict` | Starts `agy` and returns the `init` event dict |
| `restart(*, keep_conversation=False) -> dict` | Restarts subprocess; clears `conversation_id` unless `keep_conversation=True` |
| `close() -> None` | Cleanly closes stdin and terminates process group |
| `is_alive` / `init_info` / `stderr_tail` / `last_response` / `conversation_id` | Live process health, init metadata, last 30 stderr lines, last turn stats, active UUID |
| `allow_mcp(name, *, restart=True)` / `connect_mcp(...)` | Add/allow an MCP server and hot-reload the running session |
| Static helpers | `list_mcps()`, `add_mcp(...)`, `remove_mcp(name)`, `set_mcp_enabled(name, enabled)`, `allow_mcp_permanently(name, tool="*")`, `check_usage()`, `list_models()` |

---

## 5. Wiring Guide for Claude (Inference Service Integration)

When wiring `AgyClient` into Project Void's inference service (e.g., as a backend/adapter alongside `AIStudioGemmaServer` or a Pyro5/broker worker), keep these exact runtime contracts in mind:

### 5.1 Pure Text Inference vs. Agentic / Tool-Enabled Inference

- **Pure LLM inference (recommended default for a generic inference endpoint):** `agy` loads native workspace tools by default. If the inference service should **only** return model text without touching local files or shell commands, explicitly lock down permissions via `settings_override`:
  ```python
  from custom_libs.carbon4_gemini_client import AgyClient

  PURE_TEXT_SETTINGS = {
      "toolPermission": "strict",
      "permissions": {
          "deny": [
              "command(*)",
              "read_file(*)",
              "write_file(*)",
              "read_url(*)",
              "execute_url(*)",
              "mcp(*)",
              "unsandboxed(*)",
          ]
      },
  }

  client = AgyClient(
      model="gemini-4-carbon-high",
      cwd="/python/gemini",
      settings_override=PURE_TEXT_SETTINGS,
      timeout=120.0,
  )
  ```
- **Tool/MCP-enabled inference:** Pass `mcp_servers=["python-workspace"]` (or `allow_all_mcps=True`), leave `PURE_TEXT_SETTINGS` off, and raise `timeout` to `180.0`-`300.0`s because `stream()` stays open across arbitrarily many chained `step_update` tool calls until `result` arrives.

### 5.2 Session Management & `create_chat_completion(messages)` Caveat

- **Server-side state:** `agy` stores conversation history on its own `conversation_id`. Because of this, `create_chat_completion(messages)` intentionally extracts `system` messages (used only if turn 1 hasn't been sent yet) and sends **only the last `role == "user"` message** to the persistent session.
- **Important wiring rule:** Do **not** multiplex unrelated callers or distinct chat threads onto a single `AgyClient` without resetting or separating sessions:
  - **Pattern A (recommended for multi-turn chat / prompt caching):** Maintain a map `session_id -> AgyClient` (or evict/close idle clients and later recreate with `conversation_id=<saved_uuid>`). This maximizes `cache_read_tokens`.
  - **Pattern B (stateless single-shot requests):** Call `client.restart(keep_conversation=False)` between independent callers, or pass the full formatted transcript on a fresh session.
- **Multimodal caveat:** `create_chat_completion` currently extracts `type == "text"` parts from list-shaped `content` payloads. Image/audio binary parts are not sent over `agy` `stream-json` by this client; keep vision/audio payloads routed to an adapter that supports binary media, or pass local file paths when tool access is enabled.

### 5.3 Thread Safety & Concurrency

- Every mutating/streaming method on a single `AgyClient` acquires `self._lock` (`threading.RLock`), so concurrent threads sharing one instance serialize cleanly turn-by-turn.
- For **parallel** inference throughput, instantiate multiple `AgyClient` workers (one subprocess per concurrent slot). **Never** point two live `AgyClient` instances at the same `conversation_id` concurrently.

### 5.4 Streaming, Progress Events & Error Recovery

- **Streaming tokens:** Iterate `client.stream(prompt, on_event=...)` or `client.create_chat_completion(messages, stream=True)`. After the generator finishes, read `client.last_response.usage` for exact `input_tokens`, `output_tokens`, `thinking_tokens`, and `cache_read_tokens`.
- **Tool/step visibility:** Supply `on_event=fn` to inspect raw `agy` JSONL events during long turns (useful for emitting typing/tool-call telemetry to the dashboard or broker logs).
- **Recovery behavior:**
  - `AgyTimeoutError` -> subprocess was already killed; the next call to `stream()`/`ask()` automatically restarts `agy` and resumes `self.conversation_id` if one was latched.
  - `AgyError` -> inspect `client.stderr_tail` and run `AgyClient.check_usage()` to distinguish Google AI Pro 5-hour/weekly quota exhaustion from transient CLI failures.
  - `create_chat_completion` returns `cache_read_tokens` and `thinking_tokens` inside the `usage` dict alongside `prompt_tokens`, `completion_tokens`, and `total_tokens`.

---

## 6. How We Operated & Verified the Service

### 6.1 Operating `bin/carbon4_gemini_gideon` (CLI / Pipe / REPL)

```bash
# Interactive REPL (default model: gemini-4-carbon-high, cwd: /python/gemini)
carbon4_gemini_gideon --stats

# Resume last saved conversation and auto-allow specific MCP servers
carbon4_gemini_gideon --last --mcp python-workspace --stats

# Auto-allow all enabled MCPs with extended timeout for chained tool calls
carbon4_gemini_gideon --mcp-all --timeout 300

# One-shot / Unix pipe (clean stdout; stats and diagnostics go to stderr)
printf 'Reply with ONLY the word OK.\n' | carbon4_gemini_gideon --stats
carbon4_gemini_gideon -q "Summarize custom_libs/carbon4_gemini_client.py in 2 sentences."

# Local MCP registry & quota commands (zero LLM quota used)
carbon4_gemini_gideon mcp list
carbon4_gemini_gideon mcp allow python-workspace
carbon4_gemini_gideon --usage
carbon4_gemini_gideon --models
```

Inside the interactive `you>` prompt, local commands `/mcp [list|add|allow|enable|disable|remove]`, `/reset`, `/id`, `/usage`, `/stats`, and `/quit` execute locally with zero quota usage. `/mcp allow` and `/mcp add` hot-reload `agy` while preserving the active `conversation_id`.

### 6.2 Operating `bin/carbon4_gemini_ui` (Desktop Archive + Live UI)

- Launches a Vulkan-accelerated PySide6 `QWebEngineView` (`QTWEBENGINE_CHROMIUM_FLAGS="--enable-features=Vulkan --ignore-gpu-blocklist --no-sandbox"`) connected to an in-process `ThreadingHTTPServer` bound to loopback `127.0.0.1`, ephemeral port `0`.
- Connects to local PostgreSQL (`GEMINI_DB_DSN`, default `host=127.0.0.1 port=5432 user=gemini dbname=gemini`) to browse Takeout history, Canvas artifacts, attachments, and hybrid `gemini.recall()` search.
- On `POST /api/chat`, `GeminiArchiveBackend._get_agy()` lazily instantiates a persistent `AgyClient(model=self.model, cwd=/python/gemini, mcp_servers=self.mcp_servers, timeout=180.0)`, persists each live turn back into `gemini.threads` and `gemini.activities`, and shuts down the child cleanly on window close.

```bash
carbon4_gemini_ui --mcp python-workspace --maximized   # Live Pro-quota UI
carbon4_gemini_ui --offline                            # Read-only archive mode (no agy spawned)
```

### 6.3 Live Verification Record

All checks were executed live on `mobile` using Andy's Google AI Pro OAuth quota (confirmed via `agy usage` dropping from 100% -> 99% on the personal 5-hour/weekly meter, zero API-key usage):

| Check | Result | Measured Details |
| :--- | :--- | :--- |
| **Raw `agy` stream-json probe** | PASS | `init` emitted for `/python`; Turn 1 `PONG1` in 3.42s (`cache_read=0`), Turn 2 `PONG2` in 6.42s (`cache_read=8,104`) |
| **`AgyClient` 3-turn API test** | PASS | Turn 1 `ask()` `'OK'` (3.71s, `in=10,320`, `cache_read=0`); Turn 2 `stream()` `'COBALT-42'` in 2 chunks (6.81s, `cache_read=8,099`); Turn 3 `create_chat_completion()` `'COBALT-42-OK'` (`cache_read=16,499`); `is_alive` flipped `True` -> `False` on context exit |
| **CLI pipe & REPL (`carbon4_gemini_gideon`)** | PASS | Pipe test returned `'PIPED'` (3.20s, `cache_read=8,110`); 2-turn REPL recalled `ORION-7` on turn 2 (`cache_read=8,110`, clean exit 0) |
| **Carbon 4 rename & default model check** | PASS | `py_compile` + `--help` passed on all 3 `carbon4_gemini_*` files; zero lingering `argon4_gemini` references in `/python/bin` and `/python/custom_libs`; default `AgyClient()` booted `gemini-4-carbon-high` with zero flags and returned `'OK'` in **2.49s** (`thinking_tokens=21`) |

---

## 7. Current Local State & Housekeeping Notes

- **Untracked files:** `custom_libs/carbon4_gemini_client.py`, `bin/carbon4_gemini_gideon`, and `bin/carbon4_gemini_ui` are not yet committed to git on `version-2`.
- **Saved REPL session ID:** `~/.local/state/carbon4_gemini_gideon/last-conversation-id` currently holds `57647e67-0554-4165-afbe-631593b3b134`.
- **Stale `agy` MCP entry:** `~/.gemini/config/mcp_config.json` still contains a broken `gemini-void` stdio entry pointing to `/python/._bin/void_mcp_server.py` with a literal `"--"` argument (`python-workspace` is the valid stdio entry). Clean it up with:
  ```bash
  carbon4_gemini_gideon mcp remove gemini-void
  ```
- **Quota monitoring:** Run `carbon4_gemini_gideon --usage` (or `AgyClient.check_usage()`) to check remaining 5-hour and weekly Google AI Pro allowance before high-volume runs.
