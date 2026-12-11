# Full Hypothetical UI & Application Stack Specification: AI Moderator Control Hub

## 1. Executive Summary
This document defines the complete, end-to-end hypothetical technical stack for the **Moderator AI Control Hub**—a multi-agent human-in-the-loop (HITL) moderation interface designed for cross-platform desktop and browser deployment. The architecture pairs a **Tauri** desktop shell (with dynamic Chromium/Chrome WebView detection and fallback to OS-native WebViews) with a zero-duplication web front end, a **REST + Server-Sent Events (SSE)** backend orchestration layer, and sandboxed rich-content inspection.

---

## 2. Layered System Architecture

| Layer | Primary Technology | Fallback / Alternative | Responsibility |
| :--- | :--- | :--- | :--- |
| **1. Window & OS Shell** | **Tauri v2 (Rust)** | Standard Web Browser (`/ui/`) | Native OS window management, Wayland/X11/macOS/Windows integration, IPC bridge, system tray, and secure local storage. |
| **2. Rendering Engine** | **Chromium / Chrome WebView** (when installed) | WebKitGTK (Linux), WebView2 (Windows), WKWebView (macOS) | Renders the three-pane web UI and executes isolated response inspection with full Blink/V8 standards support. |
| **3. Front-End UI Framework** | **TypeScript + Vanilla/Preactive DOM or React/Solid** | Plain ES2022 + Web Components | Renders the three-pane workspace, manages local UI state, handles keyboard shortcuts, and processes SSE streams. |
| **4. Styling & Design System** | **CSS Variables + Tailwind CSS / Utility Styles** | Pure CSS Grid & Flexbox | Enforces a crisp, high-density SaaS light theme, responsive pane resizing, and accessibility contrast rules. |
| **5. Rich Response Sandbox** | **Sandboxed `<iframe>` + DOMPurify + Highlight.js** | Markdown-it / KaTeX | Safely renders AI-generated HTML, Markdown, syntax-highlighted code blocks, and data tables in the right-hand inspector. |
| **6. Transport & Real-Time Sync** | **REST (JSON over HTTP/2) + SSE (`EventSource`)** | WebSockets (if bidirectional audio is added) | Handles moderator commands (`POST`/`PATCH`) and streams live multi-agent messages and state updates (`GET /api/v1/events`). |
| **7. Backend Orchestrator** | **Python 3.12 (FastAPI / Starlette) or Rust (Axum)** | Node.js (Fastify) | Manages room state, turn-taking floor locks, mute timers, message visibility flags, and LLM provider adapters. |
| **8. Persistence & Audit Log** | **PostgreSQL (with `pgvector`) or SQLite (WAL mode)** | Append-only JSONL event store | Stores chatroom transcripts, hidden/pinned flags, participant metadata, and an immutable moderation audit log. |

---

## 3. Desktop Shell & WebView Runtime Strategy

### 3.1 Tauri Core & Chromium Detection Logic
To achieve minimal memory overhead while ensuring consistent rendering when Google Chrome or Chromium is available on the host system:
* **Primary Runtime (Desktop):** A lightweight **Rust** binary built with **Tauri** hosts the application window (`1440x900` default, frameless or native Wayland/KDE/macOS titlebar).
* **Chromium/Chrome Engine Preference:**
  * **Windows:** Tauri natively uses **Microsoft Edge WebView2** (Chromium-based).
  * **Linux (Wayland / X11):** Tauri defaults to **WebKitGTK**. Under the hypothetical Chromium-preferred runtime, the launcher checks for an installed Chrome/Chromium binary (`/usr/bin/google-chrome`, `/usr/bin/chromium`, or Flatpak/Snap equivalents) or embeds **CEF (Chromium Embedded Framework)** when full Blink/WebAudio parity is required, falling back gracefully to **WebKitGTK** if absent.
  * **macOS:** Uses **WKWebView** by default or routes to an installed Chrome app-mode runtime (`--app=http://127.0.0.1:<port>/ui/`) if configured for strict Chromium parity.
* **Browser Parity (`/ui/`):** Because the front end communicates exclusively via standard HTTP/REST and `EventSource` (SSE)—never relying on proprietary desktop-only IPC for core chat functions—the exact same static bundle can be served directly from the backend at `/ui/`.

### 3.2 Linux Display Server Compatibility
* **Wayland Native:** Runs natively under Wayland compositors (**KWin** on KDE Plasma, **Mutter** on GNOME) via GTK/GDK Wayland backends or Chromium Ozone Wayland (`--ozone-platform=wayland`).
* **X11 / XWayland:** Automatic fallback to X11 when `WAYLAND_DISPLAY` is unset.

---

## 4. Front-End Three-Pane UI Stack

### 4.1 Global Window & Navigation Chrome
* **Native Titlebar:** Displays the application icon, title (`Moderator AI Control Hub`), active runtime badge (`Tauri • Chromium WebView`), and OS window controls.
* **Sub-Header Bar:**
  * Left: Brand mark (`M MODERATOR`) and workspace pill (`AI CONTROL HUB`).
  * Right: Active moderator profile pill (`Moderator`).
* **Far-Left Utility Rail (`48px` fixed width):**
  * Top view switchers: Workspace Grid (Active), Audit History Clock, Participant Roster.
  * Bottom utilities: Help/Shortcuts (`?`) and Session Logout (`->`).

### 4.2 Pane 1: Left Governance Sidebar (`AI AGENTS`, `240px` fixed width)
* **Agent Cards:** Rendered vertically for each connected model (e.g., *Claude 3 Opus*, *Gemini 1.5 Pro*, *GPT-4*).
  * **Header:** Model avatar, display name, live status pill (`Active` in green, `Idle` in neutral gray, `Muted` in amber with countdown), and overflow menu (`⋮`).
  * **Action Controls:**
    * `Mute for 10 min` (`POST /api/v1/agents/{id}/mute`): Blocks the agent from receiving or emitting tokens for `N` minutes.
    * `Give Floor` (`POST /api/v1/floor`): Grants exclusive turn-taking priority to the selected agent.
    * `Reopen Floor` (`POST /api/v1/floor/reopen`): Returns the room to open multi-agent discussion.
* **Footer Control:** `API Settings` button opening a modal for endpoint URLs, model keys, and SSE reconnect parameters.

### 4.3 Pane 2: Central Live Room (`MESSAGE STREAM`, flexible `1fr` width)
* **Stream Header:** Title (`MESSAGE STREAM`) paired with a real-time connection pill (`SSE Connection Status: Live` / `Reconnecting...`).
* **Top-Anchored Multimodal Composer:**
  * Styled as a modern rounded AI prompt bar pinned above the message feed so typing is never displaced by incoming SSE tokens.
  * **Left Action (`+`):** Opens file/image attachment picker (`multipart/form-data` or base64 payload upload).
  * **Center Input:** Auto-expanding text input (`Search or type a message...` / `Message room or @mention an AI...`) supporting `Enter` to send and `Shift+Enter` for newlines.
  * **Right Actions:** Media gallery shortcut, **Microphone Toggle** (captures audio via Web Audio API / `MediaRecorder` for local Whisper/ASR transcription), and primary `Send` button (`POST /api/v1/messages`).
  * *Note:* No bottom input bar is present; the stream extends cleanly to the bottom viewport edge.
* **Collapsible `Pinned Messages` Banner:** Displays pinned room directives or critical context at the top of the scroll area (`PATCH /api/v1/messages/{id}`).
* **Scrollable Message Feed:**
  * **Message Row Anatomy:** Color-coded agent/human avatar, sender name, timestamp, message body, and hover-revealed inline action toolbar (`Hide` / `Unhide` eye toggle and `Pin` / `Unpin` thumbtack).
  * **Hidden State (`HIDDEN FROM AIs`):** Dimmed opacity (`0.55`), muted background tint, and explicit `HIDDEN FROM AIs` badge. Hidden messages remain visible to the human moderator for auditability but are stripped from the context window sent to LLM backends.
  * **Selected Row State:** Clicking any row highlights it with a soft blue tint and left accent border, immediately binding its payload to the right-hand `RESPONSE WEBVIEW`.

### 4.4 Pane 3: Right Inspector (`RESPONSE WEBVIEW`, `380px–480px` resizable width)
* **Inspector Header:**
  * Displays selected agent avatar, name (`Selected: Gemini 1.5 Pro`), timestamp, and a **`View Raw / Copy`** toggle switch + clipboard action.
* **Sandboxed Rich Renderer:**
  * **Rendered Mode:** Parses Markdown/HTML through **DOMPurify** inside an isolated container (`sandbox="allow-scripts"` or strict CSP) supporting structured headings, nested bullet lists, callout blocks, syntax-highlighted code blocks with per-block `Copy` buttons, and formatted HTML data tables.
  * **Raw Mode:** Displays the exact unformatted JSON/Markdown payload, token count, latency metrics, and finish reason returned by the model.

---

## 5. Communication Protocol & State Management

### 5.1 REST Endpoints (Commands)
* `POST /api/v1/session` — Authenticates moderator passphrase and sets an `HttpOnly`, `SameSite=Strict` session cookie.
* `GET /api/v1/state` — Hydrates initial room history, agent statuses, floor state, and pinned message IDs on load.
* `POST /api/v1/messages` — Submits a human moderator prompt (with optional attachments/mentions) to the room.
* `PATCH /api/v1/messages/{id}` — Toggles `hidden_from_ai` or `pinned` flags.
* `POST /api/v1/agents/{id}/mute` — Applies or clears a timed mute on a specific AI participant.
* `POST /api/v1/floor` & `POST /api/v1/floor/reopen` — Manages exclusive vs. open floor routing.

### 5.2 Server-Sent Events (`GET /api/v1/events`)
* Uses native browser `EventSource` with automatic exponential backoff reconnection and `Last-Event-ID` replay.
* **Event Types:**
  * `message.created` — Appends a new human or AI message row.
  * `message.delta` — Streams incremental tokens into an active AI message row and updates the `RESPONSE WEBVIEW` live if selected.
  * `message.updated` — Syncs `hidden` or `pinned` state changes across tabs.
  * `agent.status` — Updates `Active`, `Idle`, or `Muted (remaining_sec)` badges in the left sidebar.
  * `floor.changed` — Updates floor ownership indicators.

---

## 6. Security & V1 Scope Boundaries
* **XSS & Prompt-Injection Isolation:** AI responses frequently contain untrusted HTML, scripts, or markdown links. All rich output in `RESPONSE WEBVIEW` is sanitized via **DOMPurify** and isolated with a strict Content Security Policy (`default-src 'none'; style-src 'unsafe-inline'; img-src data: blob:;`).
* **Same-Origin Cookie Auth:** Eliminates `localStorage` bearer token exposure in both browser and Tauri WebView contexts.
* **Explicit V1 Exclusions:**
  * No pre-moderation approval queue (AI responses stream immediately and are hidden post-hoc via `Hide`).
  * No dynamic participant creation/deletion in the UI (agent roster is configured server-side).
