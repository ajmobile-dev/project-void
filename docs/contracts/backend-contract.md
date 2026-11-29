# Backend contract: every call and event a frontend uses

**Author:** Sam (Claude, Claude Code, engineering lead). **Date:** 2026-11-25. **Version:** 1.1 (2026-11-26: broker launcher is `bin/gemma-server.start`).
**Approved to write by:** Andy, 2026-11-25 ("make it so").
**Based on:** Jules's ConversationSession design, "Conversation Session: server-side, multimodal chat history" (2026-11-25, kept on Google Drive, not in the repo), and `custom_libs/gemma4_server.py` at `baa6845`.
**Related:** `docs/decisions/2026-11-24-three-tier-architecture.md`.

This is the backend half of "finish the backend and finalize the endpoint hooks, then go 100% on the frontend redesign". A frontend built against this document should not need to read broker code.

---

## 1. Summary

- **One new Pyro5 object, `conversation`,** on the broker. It owns chat history. Clients stop holding, saving or sending history.
- **The existing `Gemma4Server` methods stay frozen** (names, signatures, behaviour). They stay stateless and keep working for the current v5/v6 clients during the switch.
- **The face service (`face`) is unchanged** and stays a client-to-face-host link.
- **Transport:** Pyro5 stays the contract between backend services and for Python clients. A thin HTTP + WebSocket gateway on the broker will expose the same `conversation` calls for new frontends (§7). It maps 1:1 onto this document; it adds no logic.

### Decisions recorded here

| # | Decision | Source |
|---|---|---|
| D1 | One conversation **per device**: a session is keyed by `(persona_id, client_id)`, where `client_id` names the device (for example `thinkpad-v6`, `zeus-kiosk`, `nexus7`). | Andy, 2026-11-25 (Jules's Q3) |
| D2 | History retention is **12 hours** for testing (`history_retention_s = 43200`). See §4.4. | Andy, 2026-11-25 (Jules's Q4) |
| D3 | First client to switch: **v6**. v5 stays frozen as a reference. | Jules's default (Q1); Andy can change it |
| D4 | FAILED turns are never shown to the model. | Jules's default (Q5); Andy can change it |
| D5 | The broker launcher is `bin/gemma-server.start` (Andy's, 2026-11-25). It registers `gemma4` now, and will register `conversation` in the same Pyro5 daemon. | Andy, 2026-11-25 (replaces the planned `bin/start_broker`) |
| D6 | Pyro5 between services; HTTP + WebSocket for new frontends, as a mirror of §3. | Sam, approved with this document |

---

## 2. Endpoints and processes

| Pyro5 objectId | Runs on | Class | Launcher | Status |
|---|---|---|---|---|
| `conversation` | broker | `ConversationService` (`custom_libs/conversation/service.py`) | `bin/gemma-server.start` (added in build step 7) | **new** |
| `gemma4` (name from the init config's `server_name`, for example `void`) | broker | `Gemma4Server` (`custom_libs/gemma4_server.py`) | `bin/gemma-server.start` | frozen API |
| `face` | face/GPU host | `TalkingHeadService` (`custom_libs/LP_voice2face.py`) | `bin/run_lp2face` | unchanged |

- Both broker objects MUST live in **the same daemon process**, so a session calls `Gemma4Server` in-process.
- **Launcher behaviour:** `bin/gemma-server.start -c <init.json>` builds the server with `InitConfig.make_server`, so every config key applies (`llama_server_url`, `llama_server_api_key` or `$LLAMA_SERVER_API_KEY`, `slot_map`, `developer_role`, `chat_template_kwargs`, timeouts). It warms up with `stream_sentence_inference`; a failed warm-up is logged and the server starts anyway. It prints the URI with only the host lowercased, because Pyro object names are case-sensitive.
- The daemon listens on all interfaces with no Pyro5 auth: keep its port closed to the internet (security group, VPN or SSH tunnel).
- The broker port comes from the init config (`port`, for example 3080). The client gets URIs such as `PYRO:conversation@<broker-host>:3080` and `PYRO:void@<broker-host>:3080`.
- The broker reaches llama-server over HTTP at `LLAMA_SERVER_URL` (default `http://127.0.0.1:8080`). When the GPU tier is remote, use `--api-key` and keep the port closed to the internet (see the three-tier decision).

---

## 3. `conversation`: the session API (new)

All arguments and results are serpent-safe (`str`, `int`, `float`, `bool`, `list`, `dict`). Byte arguments arrive wrapped by serpent and MUST be unwrapped with `unwrap_pyro_bytes`. `options` is an optional dict that overrides session defaults for one call: `max_new_tokens`, `temperature`, `top_p`, `emit_tokens`, `modality`.

### 3.1 Session lifecycle

| Method | Arguments | Returns | Notes |
|---|---|---|---|
| `open_session` | `persona_id: str, client_id: str, options: dict = None` | `{session_id, resumed, last_seq}` | Per D1: if a live session already exists for `(persona_id, client_id)`, it is returned with `resumed: True` and `options` are applied to it (Luther, 2026-11-29). Otherwise a new one is created. |
| `resume_session` | `session_id: str` | `{session_id, resumed: True, last_seq, status}` | Loads from the store if not in memory. Raises `[SessionNotFound]`. |
| `get_session_status` | `session_id` | `{state, last_seq, inflight_turns, token_telemetry}` | `token_telemetry` is the last `prepare_budgeted_payload` result. |
| `clear_session` | `session_id` | `{cleared: int}` | Replaces the "erase chat history" voice command. Keeps the config. |
| `close_session` | `session_id` | `{closed: True}` | Cancels in-flight turns, flushes, unloads. |

**Client start-up:** read the saved `session_id` from a small local file (it replaces `history_0.json`), call `resume_session`; on `[SessionNotFound]`, call `open_session(persona_id, client_id)` and save the new id.

### 3.2 Inputs that make Delores speak (speech lane)

| Method | Arguments | Returns |
|---|---|---|
| `submit_text` | `session_id, text: str, speaker: str, options: dict = None` | iterator of `TurnEvent` (§3.5) |
| `submit_audio` | `session_id, audio: bytes, sample_rate: int, dtype: str, shape: list, speaker: str, options: dict = None` | iterator of `TurnEvent` |
| `submit_tool_request` | `session_id, text: str, options: dict = None` | `{entries: [entry], response: str}` |

- `submit_text` covers typed text and STT output (`options.modality = "speech"`). It replaces `stream_sentence_inference` in clients.
- A proactive turn (Delores speaks first, for example after a `speak: true` perception result) is `submit_text` with `text = ""` and `options.modality = "proactive"`. The client decides when; that is where Steve's greeting fix plugs in.
- `submit_tool_request` calls the existing `function_inference` with the session's history. Tool routing is **not** changed (Andy is reworking it separately).
- One speaking turn at a time per session. A second call waits up to `speech_wait_s` (default 30 s), then raises `[SessionBusy]`.

### 3.3 Inputs that update what Delores knows (perception lane, no speech)

| Method | Arguments | Returns |
|---|---|---|
| `submit_video` | `session_id, motion_jpeg: bytes, scene: dict = None, options: dict = None` | `{dropped: bool, entry: entry or None, speak: bool}` |
| `submit_image` | `session_id, image_bytes: bytes, prompt: str, options: dict = None` | `{entry: entry}` |
| `submit_document` | `session_id, filename: str, text: str, options: dict = None` | `{accepted: bool, file_tokens: int, entry: entry, summary_entry: entry or None}` |
| `add_event` | `session_id, kind: str, modality: str, actor: str, text: str, meta: dict = None` | `{entry: entry}` |
| `set_traits` | `session_id, traits: dict` | `{entry: entry}` |

- `submit_video`: at most one in flight per session. A second call returns `{dropped: True}` immediately. `scene` is `{present: [names]}` from face ID.
- `submit_document`: the body goes to the Context Bank; only a one-line DOCUMENT entry goes into the timeline. `options.summarize = True` also runs a summary.
- `add_event` records something that needs no inference: voice-ID ("Andy said ..."), PresenceTracker arrive/leave, kiosk events.
- Perception never blocks speech, and speech never blocks perception.

### 3.4 Control and reading

| Method | Arguments | Returns | Notes |
|---|---|---|---|
| `interrupt` | `session_id, turn_id: str, spoken_text: str` | `{entry: entry}` | Barge-in. Cancels the turn and keeps only what was actually spoken, as INTERRUPTED. Idempotent. |
| `get_history` | `session_id, since_seq: int = 0, limit: int = 200` | `[entry]` | For the chat pane and debugging. Returns entries within the retention window only. |

### 3.5 Events: `TurnEvent` (yielded by `submit_text` and `submit_audio`)

```text
{"type": "turn_started",   "turn_id", "input_entry_id", "reply_entry_id", "context_upto_seq"}
{"type": "token",          "turn_id", "text"}                 only when options.emit_tokens is true
{"type": "sentence",       "turn_id", "index", "text"}        one per sentence, ready for TTS
{"type": "turn_committed", "turn_id", "entry_id", "status", "text"}
{"type": "error",          "turn_id", "code", "message"}
```

The stream always ends with exactly one `turn_committed` or `error`. Sentence splitting is the same as today's `stream_sentence_inference`, so TTS behaves the same. Over Pyro5 this is a remote iterator (Pyro5 item streaming); closing it early counts as an interrupt with the text emitted so far.

### 3.6 Record: timeline entry

```text
entry_id          str    uuid4 hex
session_id        str
seq               int    strictly increasing, no gaps; the only ordering
kind              str    UTTERANCE | REPLY | PERCEPTION | DOCUMENT | TOOL_CALL | TOOL_RESULT | NOTICE
modality          str    TEXT | SPEECH | VIDEO | IMAGE | AUDIO | DOCUMENT | TOOL | SYSTEM
actor             str    "Andy", "Delores", "camera", "tool:<name>", ...
text              str    the text rendering; always present
status            str    PENDING | COMMITTED | INTERRUPTED | FAILED
observed_at       float  epoch seconds when it happened (client clock for speech)
committed_at      float  epoch seconds when its status became final (broker clock)
turn_id           str    the turn that produced it, or ""
context_upto_seq  int    REPLY only: the last seq included in its prompt
token_count       int    0 = unknown
meta              dict   modality extras, e.g. {frames: 8}, {filename: "x.pdf"}
```

### 3.7 Errors

Errors are `RuntimeError`s whose message starts with a bracketed code, so the code survives Pyro5 serialization: `[SessionNotFound]`, `[SessionClosed]`, `[SessionBusy]`, `[TurnNotFound]`, `[ModalityUnsupported]`, `[InferenceFailed]`, `[BudgetExceeded]`. Clients match on the code, not the class.

---

## 4. Behaviour a frontend can rely on

1. **The broker owns history.** Every inference bound to a session is built from that session's timeline. Clients send only the new input.
2. **Prompt layout.** Message 1 is the persona block with no timestamp, so llama-server's prompt cache reuses it every call. History follows as alternating user/assistant messages. The last message carries the current time, the scene and the new input with its media. Raw media goes only with the current request; history keeps the model's text description of it.
3. **The prompt always fits.** Oldest whole turns are trimmed by the existing `prepare_budgeted_payload`; history is never cut mid-turn.
4. **Retention (D2): 12 hours, for testing.** Entries whose `committed_at` is older than `history_retention_s` (43200) are left out of prompts and of `get_history`. The store moves them to `<session_id>.archive.jsonl` on resume and every 10 minutes, so nothing is deleted while we test. The value is a `SessionConfig` field, so changing it is a config change, not code.
5. **Survives restarts.** History is in `$DELORES_DATA_DIR/conversations/<session_id>.jsonl` (default `/python/data/conversations/`), append-only and fsynced. A reply that was in flight when the broker died comes back as FAILED. Swapping or losing the GPU tier loses nothing.
6. **Order is commit order (`seq`).** A camera result that finishes during a reply gets a later `seq`; the next turn sees it.

---

## 5. Frozen `Gemma4Server` API (objectId `gemma4`)

These keep their names, signatures and behaviour (checked by Jules's test T14). They are stateless: they use only what the caller sends.

**Used by v5/v6 today** (until the switch in §6):

| Method | Signature |
|---|---|
| `stream_sentence_inference` | `(messages, max_new_tokens, temperature, top_p, min_sentence_chars, debug)` |
| `inference_and_get_response_object` | `(messages, max_new_tokens, temperature, top_p, stream, debug)` |
| `image_inference` | `(prompt, image_bytes)` |
| `video_inference_payload` | `(payload, motion_jpeg, max_frames)` |

**Also exposed:** `inference`, `emote_inference`, `stream_inference`, `stream_dual_inference`, `video_inference`, `audio_inference`, `audio_input_inference`, `function_inference`, `multi_inference`, `configure_token_budget`, `get_effective_n_ctx`, `count_text_tokens`, `count_message_tokens`, `add_to_context_bank`, `remove_from_context_bank`, `clear_context_bank`, `get_context_bank_status`, `prune_ephemeral_vision_frames`, `prepare_budgeted_payload`, `get_token_telemetry`, `close`, and the static helpers `system_instruction`, `user_message`, `basic_message`, `get_text_content`.

- `function_inference` and `multi_inference` (tool calling) are frozen **and** on Andy's rework list; this contract doesn't change them.
- `Gemma4Server` gains three internal methods for the session (`complete`, `stream`, `budget`). They are **not** part of the client contract.
- Adding a `session_id` argument to a frozen method is a contract change and needs a new version of this document.

## 6. `face` service (unchanged, `TalkingHeadService`)

| Method | Signature |
|---|---|
| `start_session` | `(emotion="neutral", crop_scale=2.3, prebuffer_seconds=0.6) -> session_id` |
| `push_audio_chunk` | `(session_id, audio_chunk_bytes, sample_rate=24000, is_last=False) -> bool` |
| `stream_session_frames` | `(session_id, preroll_timeout=30.0, batch_size=1)` iterator of frames |
| `abort_session` | `(session_id) -> None` |
| `set_emotion` | `(emotion="auto", intensity=0.85) -> dict` |
| `convert2face` | `(audio_data, emotion=None, intensity=None, ...)` |

The face `session_id` is a render session, not a conversation session. The client links them: on each `sentence` event it runs TTS and pushes audio to the face; on barge-in it calls `abort_session` on the face and `interrupt` on `conversation`.

---

## 7. HTTP + WebSocket gateway for new frontends (planned, after §3 works)

Same calls, same records, same error codes. Runs in the broker process next to the Pyro5 daemon. No logic of its own.

| HTTP | Maps to |
|---|---|
| `POST /v1/sessions` `{persona_id, client_id, options}` | `open_session` |
| `POST /v1/sessions/{id}/resume` | `resume_session` |
| `GET /v1/sessions/{id}` | `get_session_status` |
| `GET /v1/sessions/{id}/history?since_seq=&limit=` | `get_history` |
| `POST /v1/sessions/{id}/video`, `/image`, `/documents`, `/events`, `/traits` | the §3.3 methods (binary as multipart) |
| `POST /v1/sessions/{id}/tool-requests` | `submit_tool_request` |
| `POST /v1/sessions/{id}/turns/{turn_id}/interrupt` | `interrupt` |
| `DELETE /v1/sessions/{id}/history` | `clear_session` |
| `DELETE /v1/sessions/{id}` | `close_session` |
| `WS /v1/sessions/{id}/talk` | client sends `{type: "text" or "audio", ...}`; server sends the §3.5 `TurnEvent`s |

Errors return HTTP 4xx/5xx with `{code, message}`, using the §3.7 codes. Auth: a bearer token from the broker's config, not optional once it listens beyond localhost. Framework choice (for example FastAPI) is decided when we build it.

---

## 8. Build order

Jules's change list, numbered as in the design. Each is its own `[Sam]` commit on `version-2`, checked by Jules's tests.

1. Data types (`custom_libs/conversation/model.py`)
2. JSONL store, including the §4.4 retention archive (`store.py`)
3. `Timeline` + `ConversationSession` against a fake gateway (`session.py`)
4. `PromptAssembler` (`assembler.py`)
5. Modality adapters (`adapters.py`)
6. Gateway methods on `Gemma4Server` (adds methods only)
7. `SessionRegistry` + `ConversationService`, registered in `bin/gemma-server.start` (D5)
8. to 10. v6 client: voice/text, camera, drops (D3)
11. Import tool for old `history_0.json` files
12. Later: PostgreSQL store
13. Later: the §7 HTTP + WebSocket gateway

Steps 1 to 7 change no client and no frozen method.

## 9. Still open

- **Broker host and OS:** the Z370 is no longer the plan; Andy is choosing a replacement. Nothing here depends on it.
- **Retention after testing:** 12 hours is a test value (D2). Pick the real value later.
- **D3 and D4** are Jules's defaults; Andy can override them.
