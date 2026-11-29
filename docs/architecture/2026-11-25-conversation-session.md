# Conversation Session: server-side, multimodal chat history

**Author:** Jules (Claude, specialized architect), https://claude.ai/code/session_01Q72ZpfhjXQjteipEd545HM
**Date:** 2026-11-25, updated 2026-11-26. **Audited commit:** `baa6845` (`version-2`, before the 2026-11-25 history rewrite that purged an old key; that hash no longer exists, and the file:line references were taken from it).
**Requested by:** Andy. **Implementers:** Sam, Steve. **Built:** items 1–7 on 2026-11-28 and 8–10 (v6) on 2026-11-29 by Luther, in `custom_libs/conversation/` (guide: its `README.md`), plus memory search hooks and a condenser for oversized input. Items 11–12 (import tool, PostgreSQL) are still open. **Status:** agreed design. All §11 questions are answered, and it matches `docs/contracts/backend-contract.md` (D1 to D4). No code has been changed.

---

## 0. How to read this document (for implementers, human or Claude)

- This is a blueprint, not code. Every diagram is a view of **one model**. Each element has a stable ID (`quid`, §3). When a diagram and the prose disagree, the **element catalogue (§3)** and **contracts (§6)** win. Raise the conflict with Jules.
- **MUST / MUST NOT** are hard requirements. **SHOULD** is the default unless you have a written reason. **MAY** is optional.
- Each numbered change (§9) is small, independently verifiable and has an acceptance check. The test plan (§10) describes how Jules will verify the work.
- File:line references point to commit `baa6845`.

---

## 1. Goal, in Andy's words, and the requirements derived from it

> The chat should be an independent, instantiable object with its own handlers and logic, exposed through the Gemma server. After a session is started, the server keeps the chat history. On any inference call, the history is passed back into inference so the conversation flows. The model is a real-time receptor of text, audio, video, function/tool calls: anything you can run inference on. Inference of any type must flow with the conversation, in real time where possible.

| Req | Requirement | Source |
|---|---|---|
| REQ-1 | The conversation is an independent, instantiable object (`ConversationSession`) with its own logic. It has no Pyro5, HTTP or UI imports. | Andy |
| REQ-2 | The Gemma broker exposes the session's operations over Pyro5. | Andy |
| REQ-3 | Once a session is opened, the broker owns its history. Clients stop holding, persisting or sending history. | Andy |
| REQ-4 | Every inference bound to a session is built from that session's history, whatever the modality. | Andy |
| REQ-5 | Every modality (text, speech, video, image, audio, document, tool) writes its input and result into the **same** timeline, in time order. | Andy |
| REQ-6 | Real time: a speaking turn streams sentences as they are generated. Perception (camera, audio events) never blocks speech, and speech never blocks perception. | Andy |
| REQ-7 | History survives a broker restart and a GPU-tier swap. Storage is replaceable (JSONL now, PostgreSQL later). | `docs/decisions/2026-11-24-three-tier-architecture.md` |
| REQ-8 | The assembled prompt always fits the token budget. Old turns are trimmed whole, never mid-turn. | `gemma4_server.py:869-981` (existing behaviour, kept) |
| REQ-9 | The frozen Pyro5 methods keep their names and signatures and behave as before. | Sam, 2026-11-25 |
| REQ-10 | Safe under concurrent producers (voice, camera threads, document drops, several clients). | Audit F1, F8, F9 |
| REQ-11 | Barge-in ready: an in-flight reply can be interrupted, and only what was actually spoken is committed. | Sam (gap: no cancel path exists) |

Out of scope: redesigning tool routing (`function_inference`, `multi_inference`, `ai_function_lib` are on Andy's rework list), the PresenceTracker logic itself (Steve's design, `research/claude-steve-and-andy-11232026.doc` §1.7; this blueprint only gives it a slot), STT/TTS/face internals.

---

## 2. As-is: how chat history works today

### 2.1 Where state lives

| State | Lives in | Reference |
|---|---|---|
| Chat history | client, global `chat: list[dict]` | `custom_libs/inference_utils.py:80` |
| History persistence | client daemon thread rewriting a JSON file every 2 s | `bin/v5_delores_ui.py:149-168` |
| Vision history | client, global `vision` list. No longer used (Andy) | `custom_libs/inference_utils.py:81-89` |
| Persona / instructions | client, rebuilt from JSON on every call | `bin/v5_delores_ui.py:270-276` |
| Household facts | client, hard-coded string in the camera path | `bin/v5_delores_ui.py:1503-1509` |
| Trait changes | client, one-shot developer notice | `bin/v5_delores_ui.py:1699-1707` |
| Context Bank | server (unused by v5) | `custom_libs/gemma4_server.py:678-750` |
| Token budget, trimming | server | `custom_libs/gemma4_server.py:869-981` |

### 2.2 As-is flow (the problem in one picture)

```mermaid
flowchart LR
    subgraph Client["Client: v5_delores_ui.py"]
        CHAT[("global chat list<br/>inference_utils.py:80")]
        PERSIST["persist_chat thread<br/>rewrites history_0.json every 2 s"]
        VOICE["process()<br/>voice and text"]
        CAM["_camera_stream_worker<br/>new thread per 5 s batch"]
        DROP["_on_files_dropped<br/>image and PDF"]
    end
    subgraph Broker["Broker: gemma4_server.py"]
        BUDGET["prepare_budgeted_payload<br/>pins ALL developer messages"]
        LLM["llama-server"]
    end
    VOICE -- "append user + reply" --> CHAT
    CAM -- "append camera dict" --> CHAT
    DROP -- "append full PDF text" --> CHAT
    CHAT --> PERSIST
    VOICE -- "instructions + current_time + JSON(chat) as ONE developer message" --> BUDGET
    CAM -- "same, JSON(chat) sent TWICE" --> BUDGET
    DROP -- "stateless, no history" --> BUDGET
    BUDGET --> LLM
```

### 2.3 As-is sequence: one voice turn (`process()`)

```mermaid
sequenceDiagram
    autonumber
    participant UI as v5 process()
    participant G as chat global list
    participant S as Gemma4Server
    participant L as llama-server
    UI->>UI: wait while messagingInProgress (busy loop, no lock)
    UI->>UI: build payload = instructions with current_time
    UI->>UI: append developer JSON system_memory with whole chat
    UI->>G: add_chat_entry(user) BEFORE inference
    UI->>S: stream_sentence_inference(messages)
    S->>S: prepare_budgeted_payload pins the history blob, trims nothing
    S->>L: POST /v1/chat/completions stream
    loop each sentence
        L-->>S: tokens
        S-->>UI: sentence
    end
    alt reply received
        UI->>G: add_chat_entry(assistant reply)
    else exception
        UI->>UI: no assistant entry, history ends user, user
    end
```

---

## 3. Element catalogue (the model)

All new elements live in the package `custom_libs/conversation/` (`P_CONV [7E5A1C000001]`). Quids are stable. Refer to them in commits and questions.

| quid | Element | Kind | Responsibility (one line) |
|---|---|---|---|
| 7E5A1C000010 | `ConversationSession` | class `<<capsule>>` | Owns one conversation: timeline, turn lanes, prompt assembly, persistence. Single writer. |
| 7E5A1C000011 | `Timeline` | class | Ordered, append-only list of `TimelineEntry`. Assigns `seq`. |
| 7E5A1C000012 | `TimelineEntry` | `<<dataclass>>` | One thing that happened in the conversation, any modality. |
| 7E5A1C000013 | `EntryKind` | `<<enumeration>>` | UTTERANCE, REPLY, PERCEPTION, DOCUMENT, TOOL_CALL, TOOL_RESULT, NOTICE |
| 7E5A1C000014 | `Modality` | `<<enumeration>>` | TEXT, SPEECH, VIDEO, IMAGE, AUDIO, DOCUMENT, TOOL, SYSTEM |
| 7E5A1C000015 | `EntryStatus` | `<<enumeration>>` | PENDING, COMMITTED, INTERRUPTED, FAILED |
| 7E5A1C000016 | `Turn` | class | One inference run bound to a session: lane, state, context snapshot, cancel handle. |
| 7E5A1C000017 | `PromptAssembler` | class (pure) | Timeline + new input → llama-server `messages`, in the layout of §5. |
| 7E5A1C000018 | `SessionRegistry` | class | Creates, finds, resumes, evicts and closes sessions by `session_id`. |
| 7E5A1C000019 | `IConversationStore` | `<<interface>>` (Protocol) | Durable storage of entries and status changes. |
| 7E5A1C00001A | `JsonlConversationStore` | class | Append-only JSONL per session (now). |
| 7E5A1C00001B | `PostgresConversationStore` | class | `chat_sessions` / `chat_history` tables (later, Nov 19 design). |
| 7E5A1C00001C | `IInferenceGateway` | `<<interface>>` (Protocol) | `complete(payload)` / `stream(payload)` / `count_tokens(text)` / `budget(messages, max_new)`. |
| 7E5A1C00001D | `IModalityAdapter` | `<<interface>>` (Protocol) | Turns one modality's input into prompt parts, and its result into entries. |
| 7E5A1C00001E | `TextAdapter` | class | Text and transcribed speech. |
| 7E5A1C00001F | `VideoAdapter` | class | MJPEG → sampled frames (reuses `_jpeg_frames_from_mjpeg`, `_jpeg_parts`). |
| 7E5A1C000020 | `ImageAdapter` | class | Single image (reuses `image_inference` format detection). |
| 7E5A1C000021 | `AudioAdapter` | class | Raw audio → `input_audio` part (reuses `_audio_data_uri`). |
| 7E5A1C000022 | `DocumentAdapter` | class | Document text → Context Bank + DOCUMENT entry. |
| 7E5A1C000023 | `ToolAdapter` | class | Wraps the **existing** `function_inference` result into TOOL_CALL / TOOL_RESULT entries. No routing changes. |
| 7E5A1C000024 | `ConversationService` | class `<<boundary>>`, Pyro5-exposed | The Pyro5 face of the registry (§6). Registered as objectId `conversation`. |
| 7E5A1C000025 | `Gemma4Server` | existing class | Realizes `IInferenceGateway` (thin methods over its existing private helpers). Frozen API untouched. |
| 7E5A1C000026 | `IPerceptionFilter` | `<<interface>>` (Protocol) | Decides whether a perception result becomes an entry, and whether it should prompt speech. |
| 7E5A1C000027 | `PresenceTracker` | class (Steve) | Realizes `IPerceptionFilter` for faces: change-only arrive/leave events. |
| 7E5A1C000028 | `SessionConfig` | `<<dataclass>>` | Persona, instructions, household facts, sampling defaults, timeouts, media retention. |
| 7E5A1C000029 | `TurnEvent` | `<<dataclass>>` | One item yielded by streaming methods (§6.3). |

---

## 4. To-be structure

### 4.1 Deployment (three tiers)

```mermaid
flowchart LR
    subgraph T3["Tier 3: clients"]
        V5["v5 / v6 dashboard"]
        K["zeus kiosk"]
        N7["Nexus 7"]
    end
    subgraph T2["Tier 2: broker host"]
        CS["ConversationService<br/>Pyro5 objectId conversation"]
        REG["SessionRegistry"]
        SES["ConversationSession x N"]
        GS["Gemma4Server<br/>Pyro5 objectId gemma4 (frozen API)"]
        ST[("IConversationStore<br/>JSONL now, PostgreSQL later")]
    end
    subgraph T1["Tier 1: GPU (EC2)"]
        LS["llama-server<br/>parallel slots"]
    end
    V5 -- "Pyro5 + session_id" --> CS
    K -- "Pyro5 + session_id" --> CS
    N7 -- "Pyro5 + session_id" --> CS
    V5 -. "legacy stateless calls, unchanged" .-> GS
    CS --> REG --> SES
    SES -- "IInferenceGateway" --> GS
    SES --> ST
    GS -- "HTTP /v1/chat/completions, /tokenize" --> LS
```

Both Pyro5 objects MUST be registered in the **same daemon process**, so the session can call `Gemma4Server` in-process (no second network hop). That daemon is created in `bin/gemma-server.start` (added in `fb808a6`), so `conversation` is registered there, beside `Gemma4Server`.

### 4.2 Class diagram: conversation core

```mermaid
classDiagram
    direction LR
    class ConversationSession {
        <<capsule>>
        +session_id str
        +config SessionConfig
        -timeline Timeline
        -store IConversationStore
        -gateway IInferenceGateway
        -assembler PromptAssembler
        -lock threading.Lock
        -speech_lane threading.Lock
        -perception_inflight set~str~
        +submit(adapter, request) Iterator~TurnEvent~
        +observe(adapter, request) TimelineEntry
        +add_entry(kind, modality, actor, text, meta) TimelineEntry
        +interrupt(turn_id, spoken_text) TimelineEntry
        +history(since_seq, limit) list~TimelineEntry~
        +clear() int
        +status() dict
    }
    class Timeline {
        -entries list~TimelineEntry~
        -next_seq int
        +append(entry) int
        +update_status(entry_id, status, text) None
        +committed_upto(seq) list~TimelineEntry~
        +last_seq() int
    }
    class TimelineEntry {
        <<dataclass>>
        +entry_id str
        +session_id str
        +seq int
        +kind EntryKind
        +modality Modality
        +actor str
        +text str
        +status EntryStatus
        +observed_at float
        +committed_at float
        +turn_id str
        +context_upto_seq int
        +token_count int
        +meta dict
    }
    class Turn {
        +turn_id str
        +lane str
        +state str
        +context_upto_seq int
        +reply_entry_id str
        +started_at float
        +deadline float
        +cancel() None
    }
    class PromptAssembler {
        +assemble(config, entries, new_input_parts, scene) list~dict~
    }
    class SessionRegistry {
        -sessions dict~str, ConversationSession~
        -lock threading.Lock
        +open(config, session_id) ConversationSession
        +get(session_id) ConversationSession
        +close(session_id) None
        +evict_idle(now) list~str~
    }
    class IConversationStore {
        <<interface>>
        +create_session(session_id, config) None
        +append(entry) None
        +update_status(session_id, entry_id, status, text) None
        +load(session_id) list~TimelineEntry~
        +load_config(session_id) SessionConfig
        +list_sessions() list~str~
    }
    class JsonlConversationStore
    class PostgresConversationStore
    class IInferenceGateway {
        <<interface>>
        +complete(messages, max_new_tokens, slot_key, sampling) dict
        +stream(messages, max_new_tokens, slot_key, sampling) Iterator~str~
        +budget(messages, max_new_tokens) tuple
    }
    SessionRegistry "1" *-- "0..*" ConversationSession : owns
    ConversationSession "1" *-- "1" Timeline : owns
    Timeline "1" *-- "0..*" TimelineEntry : ordered by seq
    ConversationSession "1" *-- "0..*" Turn : in flight
    ConversationSession ..> PromptAssembler : uses
    ConversationSession o-- IConversationStore : injected
    ConversationSession o-- IInferenceGateway : injected
    JsonlConversationStore ..|> IConversationStore
    PostgresConversationStore ..|> IConversationStore
```

### 4.3 Class diagram: modalities and the Pyro5 boundary

```mermaid
classDiagram
    direction LR
    class ConversationService {
        <<boundary>>
        -registry SessionRegistry
        -adapters dict~str, IModalityAdapter~
        +open_session(persona_id, client_id, options) dict
        +resume_session(session_id) dict
        +submit_text(session_id, text, speaker, options) Iterator~dict~
        +submit_audio(session_id, audio, sample_rate, dtype, shape, speaker, options) Iterator~dict~
        +submit_video(session_id, motion_jpeg, scene, options) dict
        +submit_image(session_id, image_bytes, prompt, options) dict
        +submit_document(session_id, filename, text, options) dict
        +submit_tool_request(session_id, text, options) dict
        +add_event(session_id, kind, modality, actor, text, meta) dict
        +interrupt(session_id, turn_id, spoken_text) dict
        +set_traits(session_id, traits) dict
        +get_history(session_id, since_seq, limit) list
        +get_session_status(session_id) dict
        +clear_session(session_id) dict
        +close_session(session_id) dict
    }
    class IModalityAdapter {
        <<interface>>
        +modality Modality
        +lane str
        +slot_key str
        +input_entry(request) TimelineEntry
        +prompt_parts(request) list~dict~
        +result_entry(request, text) TimelineEntry
        +sampling(config) dict
    }
    class TextAdapter
    class VideoAdapter
    class ImageAdapter
    class AudioAdapter
    class DocumentAdapter
    class ToolAdapter
    class IPerceptionFilter {
        <<interface>>
        +accept(session, result_entry, scene) Decision
    }
    class PresenceTracker
    class Gemma4Server {
        <<existing>>
        +complete(...) dict
        +stream(...) Iterator~str~
        +budget(...) tuple
    }
    class IInferenceGateway {
        <<interface>>
    }
    ConversationService ..> IModalityAdapter : dispatches by method
    TextAdapter ..|> IModalityAdapter
    VideoAdapter ..|> IModalityAdapter
    ImageAdapter ..|> IModalityAdapter
    AudioAdapter ..|> IModalityAdapter
    DocumentAdapter ..|> IModalityAdapter
    ToolAdapter ..|> IModalityAdapter
    VideoAdapter o-- IPerceptionFilter : optional
    PresenceTracker ..|> IPerceptionFilter
    Gemma4Server ..|> IInferenceGateway
    ToolAdapter ..> Gemma4Server : calls existing function_inference
```

### 4.4 Rules for the structure (MUST)

1. `custom_libs/conversation/` MUST NOT import Pyro5, requests, PyQt6 or `gemma4_server`. It depends only on the two Protocols (`IInferenceGateway`, `IConversationStore`). This is what makes the session independent and testable (REQ-1).
2. `ConversationService` is the **only** Pyro5-exposed class in the package. It MUST be a separate class registered beside `Gemma4Server`, not new methods on `Gemma4Server`. `Gemma4Server` already carries 30+ public methods across transport, budgeting, Context Bank, multimodal and tool routing (finding F10). It must not also become the conversation.
3. `Gemma4Server` gains only the three gateway methods (`complete`, `stream`, `budget`), and they MUST be one-liners over its existing private helpers (`_chat_payload`, `_complete`, `client.chat_stream`, `prepare_budgeted_payload`). The gateway methods are not part of the client contract.
4. One `ConversationSession` instance per `session_id` per broker process. All mutations go through it (the single-writer rule).
5. A Context Bank SHOULD become per-session (`DocumentAdapter` writes to the session's bank). Until then, the existing global bank is used and documented as shared.

---

## 5. The prompt layout (`PromptAssembler`)

This is the core of REQ-4 and REQ-5, and the fix for findings F3, F4 and F5. Follow it exactly.

### 5.1 Rendering rules

The assembler turns `config` + committed entries (`seq <= context_upto_seq`, status COMMITTED or INTERRUPTED) + the new input into this list, in this order:

| # | Message | Role | Content | Stable across calls? |
|---|---|---|---|---|
| 1 | Persona block | `developer` | Instructions JSON **without** `current_time`, household facts, then the Context Bank block | **Yes**. This is the prompt-cache prefix. MUST NOT contain timestamps. |
| 2..n | History | `user` / `assistant`, alternating | Rendered from entries by the table in §5.2 | Yes, apart from trimming |
| n+1 | Now block + new input | `user` | `[now 2026-11-25 03:01:05 UTC]`, then `[scene] present: Andy` (if any), then the new input text, then this request's media parts (frames / audio / image) | No, always last |

### 5.2 Entry → message mapping

| Entry kind | Rendered as | Example text |
|---|---|---|
| UTTERANCE (text / speech) | user-side line | `[Andy 03:00:41] can you see me?` |
| REPLY (COMMITTED) | `assistant` message, the plain reply text | `Yes, you're at the desk.` |
| REPLY (INTERRUPTED) | `assistant` message: spoken text + ` [interrupted]` | `I was thinking we could [interrupted]` |
| PERCEPTION | user-side line | `[perception camera 03:00:55] Andy arrived. Joziah left.` |
| DOCUMENT | user-side line (body is in the Context Bank, not repeated) | `[document 03:01:00] Andy shared report.pdf (4,210 tokens, in Context Bank)` |
| TOOL_CALL | `assistant` message | ``Executed `weather.get_forecast({"city": "Austin"})`.`` (same shape as `_synthesis_messages`, `gemma4_server.py:1610-1621`) |
| TOOL_RESULT | user-side line | `[tool result weather.get_forecast success] {...}` |
| NOTICE (traits, system) | user-side line | `[notice 03:01:02] personality sliders: openness 70, verbosity 30` |
| any FAILED / PENDING | **not rendered** | |

**Merging rule (MUST):** consecutive user-side lines merge into **one** `user` message, joined by `\n`. Consecutive `assistant` messages merge the same way. That guarantees strict user/assistant alternation, so the existing trimmer (`prepare_budgeted_payload`, pair-wise at `gemma4_server.py:924-949`) and the Gemma guardrail (`:954-956`) keep working unchanged (REQ-8).

**Media retention (MUST):** raw media (frames, audio, images) is attached **only to the current request** (message n+1). History carries the model's text rendering of what it saw or heard. `SessionConfig.media_history_frames` (default 0) MAY keep the last N frames for vision continuity. If used, those frames ride on the newest PERCEPTION line and remain subject to `prune_ephemeral_vision_frames`.

### 5.3 Assembly as an activity

```mermaid
flowchart TD
    A["start: assemble(config, entries, new_parts, scene)"] --> B["msg 1 = developer persona block<br/>(no timestamps) + Context Bank"]
    B --> C{"next entry<br/>seq up to context_upto_seq?"}
    C -- "no more" --> H["msg n+1 = user: now block + scene + new input + media parts"]
    C -- "yes" --> D{"status COMMITTED<br/>or INTERRUPTED?"}
    D -- "no" --> C
    D -- "yes" --> E{"renders as assistant?<br/>(REPLY, TOOL_CALL)"}
    E -- "yes" --> F["append to assistant buffer<br/>(flush user buffer first)"]
    E -- "no" --> G["append line to user buffer<br/>(flush assistant buffer first)"]
    F --> C
    G --> C
    H --> I["merge: if the last history message is user,<br/>fold it into msg n+1"]
    I --> J["hand to IInferenceGateway.budget()<br/>= prepare_budgeted_payload, trims oldest pairs"]
    J --> K["end: budgeted messages + safe_max_new_tokens"]
```

### 5.4 Before / after for the history payload

```mermaid
flowchart LR
    subgraph Before["BEFORE (v5 today)"]
        B1["developer: instructions + current_time (changes every second)"]
        B2["developer: current_time"]
        B3["developer: JSON system_memory = WHOLE chat (pinned, never trimmed)"]
        B4["user: new text"]
        B1 --> B2 --> B3 --> B4
    end
    subgraph After["AFTER"]
        A1["developer: persona + Context Bank (byte-stable, cache prefix)"]
        A2["user / assistant turns rendered from Timeline (trimmed by pairs)"]
        A3["user: now + scene + new input + media"]
        A1 --> A2 --> A3
    end
```

---

## 6. Contracts

### 6.1 `ConversationService` Pyro5 API (new, objectId `conversation`)

All arguments and returns are serpent-safe: `str`, `int`, `float`, `bool`, `list`, `dict`. Byte arguments MUST go through `unwrap_pyro_bytes`. `options` is an optional `dict` that overrides `SessionConfig` defaults for that call (`max_new_tokens`, `temperature`, `top_p`, `emit_tokens`).

| Method | Args | Returns | Lane | Notes |
|---|---|---|---|---|
| `open_session` | `persona_id: str, client_id: str, options: dict = None` | `{session_id, resumed: False, last_seq}` | none | Creates the session and writes `SessionConfig` to the store. |
| `resume_session` | `session_id: str` | `{session_id, resumed: True, last_seq, status}` | none | Loads from the store if not in memory. Raises `[SessionNotFound]`. |
| `submit_text` | `session_id, text: str, speaker: str, options: dict = None` | iterator of `TurnEvent` dicts (§6.3) | speech | Text and STT speech (`options.modality = "speech"`). The replacement for `stream_sentence_inference` in clients. |
| `submit_audio` | `session_id, audio: bytes, sample_rate: int, dtype: str, shape: list, speaker: str, options: dict = None` | iterator of `TurnEvent` dicts | speech | Raw audio sent to Gemma's audio input. The input entry is written as UTTERANCE with `modality=AUDIO`, text = `options.transcript` or `[audio]`. |
| `submit_video` | `session_id, motion_jpeg: bytes, scene: dict = None, options: dict = None` | `{dropped: bool, entry: dict or None, speak: bool}` | perception | At most one in flight per session. A second call while one is running returns `dropped: True` straight away (fixes F9). `scene` = `{present: [names]}` from face ID. |
| `submit_image` | `session_id, image_bytes: bytes, prompt: str, options: dict = None` | `{entry: dict}` | perception | A dropped photo: the description becomes a PERCEPTION entry, `modality=IMAGE`. |
| `submit_document` | `session_id, filename: str, text: str, options: dict = None` | `{accepted, file_tokens, entry: dict, summary_entry: dict or None}` | none / perception | Body goes to the Context Bank, DOCUMENT entry to the timeline. `options.summarize=True` runs a summary turn on the perception lane. |
| `submit_tool_request` | `session_id, text: str, options: dict = None` | `{entries: [dict], response: str}` | speech | Calls existing `function_inference` with the assembled history. Writes UTTERANCE, TOOL_CALL, TOOL_RESULT and REPLY. Routing unchanged. |
| `add_event` | `session_id, kind: str, modality: str, actor: str, text: str, meta: dict = None` | `{entry: dict}` | none | External perception, without inference: voice-ID ("Andy said ..."), PresenceTracker arrive/leave, kiosk events. |
| `interrupt` | `session_id, turn_id: str, spoken_text: str` | `{entry: dict}` | none | Barge-in (REQ-11). Cancels the turn and commits only `spoken_text`, as INTERRUPTED. Idempotent. |
| `set_traits` | `session_id, traits: dict` | `{entry: dict}` | none | Writes a NOTICE entry and updates `SessionConfig.traits`. |
| `get_history` | `session_id, since_seq: int = 0, limit: int = 200` | `[entry dict]` | none | For UIs (chat pane) and debugging. |
| `get_session_status` | `session_id` | `{state, last_seq, inflight_turns, token_telemetry}` | none | Includes the last `prepare_budgeted_payload` telemetry. |
| `clear_session` | `session_id` | `{cleared: int}` | none | Replaces the "erase chat history" voice command. Clears the timeline in memory and in the store. Config kept. |
| `close_session` | `session_id` | `{closed: True}` | none | Cancels in-flight turns, flushes and unloads. |

**Errors.** Raise `RuntimeError` subclasses whose message starts with a bracketed code, so the code survives Pyro5 serialization even if the class does not: `[SessionNotFound]`, `[SessionClosed]`, `[SessionBusy]`, `[TurnNotFound]`, `[ModalityUnsupported]`, `[InferenceFailed]`, `[BudgetExceeded]`.

**Frozen methods (REQ-9).** `stream_sentence_inference`, `inference_and_get_response_object`, `image_inference`, `video_inference_payload`, and the face service methods are **not changed**. They stay stateless. Adding a `session_id` keyword to them is NOT part of this design. If wanted later, it is a frozen-signature change and goes through Sam's contract document.

### 6.2 `TimelineEntry` record (wire and storage form)

```text
entry_id          str    uuid4 hex
session_id        str
seq               int    assigned by Timeline.append under the session lock; strictly increasing, no gaps
kind              str    EntryKind name
modality          str    Modality name
actor             str    "Andy", "Delores", "camera", "tool:weather.get_forecast", ...
text              str    canonical text rendering; ALWAYS present (may be "" only while PENDING)
status            str    EntryStatus name
observed_at       float  epoch seconds when the input happened (client clock for speech, frame time for video)
committed_at      float  epoch seconds when status became final (broker clock)
turn_id           str    the turn that produced it, or ""
context_upto_seq  int    REPLY only: last seq included in its prompt (for tests and debugging)
token_count       int    cached token count of the rendered line, 0 = unknown
meta              dict   modality extras: {frames: 8}, {filename: "x.pdf"}, {function: ..., args: ...}, {interrupted_at_char: 42}
```

Order is by `seq` (commit order), not `observed_at`. A camera result that finishes after a voice reply has started gets a later `seq`, and the **next** turn sees it. That is intended: one source of order, no re-sorting.

### 6.3 `TurnEvent` (items yielded by `submit_text` / `submit_audio`)

```text
{"type": "turn_started",   "turn_id", "input_entry_id", "reply_entry_id", "context_upto_seq"}
{"type": "token",          "turn_id", "text"}                 only if options.emit_tokens
{"type": "sentence",       "turn_id", "index", "text"}        one per sentence, for TTS
{"type": "turn_committed", "turn_id", "entry_id", "status", "text"}
{"type": "error",          "turn_id", "code", "message"}      then the iterator ends
```

The iterator MUST always end with exactly one `turn_committed` or `error` event. Sentence splitting reuses `Gemma4Server._sentence_chunks` (`gemma4_server.py:1118-1147`) through the gateway, so TTS behaviour is identical to today.

### 6.4 `IConversationStore` semantics

- `append(entry)` and `update_status(...)` MUST be durable when they return. JSONL: one line per operation, `{"op": "append", "entry": {...}}` / `{"op": "status", "entry_id", "status", "text", "committed_at"}`, flushed and `fsync`ed. A crash can lose at most the operation in progress, never earlier lines.
- `load(session_id)` replays the log. A trailing half-written line is ignored with a WARN. PENDING entries found on load become FAILED (the broker died mid-turn).
- JSONL location: `$DELORES_DATA_DIR/conversations/<session_id>.jsonl` (default `/python/data/conversations/`). Never in the repo. Not hard-coded in the class: passed in by the composition root.
- PostgreSQL (later): `chat_sessions(session_id pk, persona_id, client_id, config jsonb, created_at, closed_at)` and `chat_history(entry_id pk, session_id fk, seq, kind, modality, actor, text, status, observed_at, committed_at, turn_id, context_upto_seq, token_count, meta jsonb, embedding vector(1536) null, unique(session_id, seq))`, with an index on `(session_id, seq)`. This matches the 2026-11-19 design, which planned `chat_sessions` and `chat_history`.

---

## 7. Behaviour

### 7.1 `ConversationSession` statechart

```mermaid
stateDiagram-v2
    [*] --> Created
    Created --> Active : open_session / store.create_session
    Created --> Active : resume_session / store.load, PENDING to FAILED
    state Active {
        [*] --> Idle
        Idle --> Speaking : submit_text or submit_audio [speech lane free] / snapshot context_upto_seq
        Speaking --> Idle : stream finished / commit REPLY
        Speaking --> Idle : interrupt / commit spoken_text as INTERRUPTED
        Speaking --> Idle : inference error / REPLY FAILED, emit error
        Speaking --> Idle : turn deadline passed / cancel, REPLY FAILED
        Speaking --> Idle : client iterator closed / cancel, REPLY INTERRUPTED with emitted text
        --
        [*] --> Watching
        Watching --> Perceiving : submit_video or submit_image or summarize
        Perceiving --> Watching : result / filter.accept then append PERCEPTION
        Perceiving --> Watching : error or deadline / log WARN, no entry
    }
    Active --> Suspended : idle for idle_timeout_s / unload from memory
    Suspended --> Active : resume_session or any submit / store.load
    Active --> Closed : close_session / cancel turns
    Suspended --> Closed : close_session
    Closed --> [*]
```

The two regions run **concurrently**. That is the real-time rule (REQ-6): speaking never waits for perceiving, and perceiving never waits for speaking. Each region allows one turn at a time. A `submit_text` that arrives while Speaking waits up to `SessionConfig.speech_wait_s` (default 30) for the lane, then raises `[SessionBusy]`. A `submit_video` that arrives while Perceiving is dropped straight away (`dropped: True`).

### 7.2 Entry status statechart

```mermaid
stateDiagram-v2
    [*] --> PENDING : REPLY created at turn start
    [*] --> COMMITTED : UTTERANCE, PERCEPTION, DOCUMENT, TOOL_*, NOTICE (append final)
    PENDING --> COMMITTED : stream finished
    PENDING --> INTERRUPTED : interrupt(spoken_text) or client gone
    PENDING --> FAILED : error, deadline, or found PENDING on load
    COMMITTED --> [*]
    INTERRUPTED --> [*]
    FAILED --> [*]
```

Final states never change, except through `clear_session`, which removes entries. Only COMMITTED and INTERRUPTED entries are ever rendered into a prompt.

### 7.3 Locking rules (MUST; these resolve F1, F8, F9)

1. `session.lock` guards the timeline and in-flight bookkeeping. It is held only for in-memory changes and the store write, **never during inference**.
2. `speech_lane` is a separate lock. It is held for the whole Speaking turn.
3. Perception admission is a check-and-set on `perception_inflight`, done under `session.lock`.
4. The context snapshot (`context_upto_seq`) is taken under `session.lock` at turn start. The prompt is then assembled from that snapshot outside the lock.
5. Every turn body runs in `try / except / finally`. `finally` MUST release the lane and leave the REPLY in a final status. No path may leave a REPLY PENDING (L5).
6. Every gateway call has a deadline (`SessionConfig.turn_timeout_s`, default 120). Cancel = close the streaming HTTP response. llama-server stops generating when the client disconnects. That is inferred, not verified; acceptance test T11 checks it.
7. `SessionRegistry.lock` guards only the sessions dict. Lock order is always registry, then session. A session lock is never held while taking the registry lock.

### 7.4 Sequence: open or resume a session

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant CS as ConversationService
    participant R as SessionRegistry
    participant S as ConversationSession
    participant ST as IConversationStore
    C->>CS: resume_session(session_id saved by the client)
    CS->>R: get(session_id)
    alt in memory
        R-->>CS: session
    else on disk only
        R->>ST: load(session_id)
        ST-->>R: entries (PENDING become FAILED)
        R->>S: create(config, entries)
        R-->>CS: session
    else unknown
        R-->>CS: SessionNotFound
        CS->>R: open(config for persona_id)
        R->>ST: create_session(new_id, config)
        R-->>CS: new session
    end
    CS-->>C: session_id, resumed, last_seq
```

The client stores `session_id` locally (one small file, replacing `history_0.json`) and calls `resume_session` at start-up, falling back to `open_session`.

### 7.5 Sequence: a speaking turn (voice or typed text)

```mermaid
sequenceDiagram
    autonumber
    participant C as Client (STT then TTS)
    participant CS as ConversationService
    participant S as ConversationSession
    participant A as PromptAssembler
    participant G as Gemma4Server gateway
    participant L as llama-server
    participant ST as Store
    C->>CS: submit_text(session_id, text, speaker)
    CS->>S: submit(TextAdapter, request)
    S->>S: acquire speech_lane (wait up to speech_wait_s)
    critical session.lock
        S->>S: append UTTERANCE (COMMITTED), seq = k
        S->>S: create REPLY (PENDING), context_upto_seq = k
        S->>ST: append UTTERANCE, append REPLY
    end
    S-->>C: turn_started(turn_id, reply_entry_id, k)
    S->>A: assemble(config, entries up to k, new input)
    A-->>S: messages
    S->>G: budget(messages, max_new_tokens)
    G-->>S: budgeted messages, safe_max
    S->>G: stream(messages, slot chat)
    G->>L: POST /v1/chat/completions stream
    loop each sentence
        L-->>G: tokens
        G-->>S: sentence
        S-->>C: sentence(index, text)
    end
    critical session.lock
        S->>S: REPLY COMMITTED with full text
        S->>ST: update_status(REPLY, COMMITTED, text)
    end
    S->>S: release speech_lane (finally)
    S-->>C: turn_committed(entry_id, COMMITTED, text)
```

### 7.6 Sequence: camera perception during a speaking turn

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant CS as ConversationService
    participant S as ConversationSession
    participant F as IPerceptionFilter (PresenceTracker)
    participant G as Gemma4Server gateway
    par speaking region
        C->>CS: submit_text(session_id, "what time is it")
        CS->>S: speaking turn, context_upto_seq = 40
        S-->>C: sentences...
        S->>S: REPLY seq 41 created, committed at end
    and perceiving region
        C->>CS: submit_video(session_id, mjpeg, scene present Andy)
        CS->>S: perception admission
        alt a video turn is already in flight
            S-->>CS: dropped
            CS-->>C: dropped True
        else lane free
            S->>G: complete(persona + history up to 41 + frames, slot vision)
            G-->>S: description text
            S->>F: accept(entry, scene)
            alt change worth recording
                F-->>S: record, speak = arrival of Andy
                S->>S: append PERCEPTION, seq 42
                S-->>CS: entry, speak
                CS-->>C: entry, speak
            else no change
                F-->>S: drop
                CS-->>C: entry None, speak False
            end
        end
    end
    Note over S: The next speaking turn has context_upto_seq >= 42, so it knows Andy arrived.
```

When `speak` is true, the **client** decides whether to start a speaking turn (for example `submit_text` with `options.modality = "proactive"` and an empty text). Keeping proactive speech in the client's hands keeps the broker simple, and that client-side decision is where Steve's greeting fix plugs in.

### 7.7 Sequence: barge-in

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant CS as ConversationService
    participant S as ConversationSession
    participant G as Gemma4Server gateway
    C->>CS: submit_text(...) (turn T streaming)
    CS-->>C: sentence 0, sentence 1
    Note over C: Andy starts speaking, the client stops TTS after part of sentence 1
    C->>CS: interrupt(session_id, T, spoken_text = sentence 0 + part of 1)
    CS->>S: interrupt(T, spoken_text)
    S->>G: cancel stream (close HTTP response)
    critical session.lock
        S->>S: REPLY INTERRUPTED, text = spoken_text
    end
    S-->>CS: entry
    CS-->>C: entry
    Note over S: The speaking iterator ends with turn_committed(status INTERRUPTED), and the lane is released in finally.
    C->>CS: submit_text(session_id, Andy's new words)
```

### 7.8 Sequence: document drop and tool request (short form)

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant CS as ConversationService
    participant S as ConversationSession
    participant GS as Gemma4Server
    C->>CS: submit_document(session_id, "report.pdf", text)
    CS->>GS: add_to_context_bank(filename, text) (existing method)
    alt accepted
        CS->>S: append DOCUMENT entry with file_tokens
        opt options.summarize
            S->>GS: complete(persona + bank + history, slot vision)
            S->>S: append PERCEPTION summary
        end
    else rejected by budget
        CS-->>C: accepted False, message
    end
    C->>CS: submit_tool_request(session_id, "what's the weather")
    CS->>S: speaking lane, append UTTERANCE
    S->>GS: function_inference(assembled history) (existing, unchanged)
    GS-->>S: called, function_name, arguments, result, response
    S->>S: append TOOL_CALL, TOOL_RESULT, REPLY
    CS-->>C: entries, response
```

---

## 8. Check Model audit of the current code (`baa6845`)

| # | Rule | Element (file:line) | Severity | Finding | Fixed by |
|---|---|---|---|---|---|
| F1 | L8 | `custom_libs/inference_utils.py:80`, `bin/v5_delores_ui.py:1351,1366,1526,1716,1742` | ERROR | The global `chat` list is appended from camera threads, drop threads and the voice path with no lock. `persist_chat` (`v5:163`) serializes it at the same time, and `json.dumps` can raise if a dict is changed mid-dump. | §7.3, single writer |
| F2 | L6 / L5 | `bin/v5_delores_ui.py:159-168` | ERROR | `persist_chat` rewrites the whole file non-atomically, never closes the handle, and runs with no try. The first exception kills the thread, so history stops saving for the rest of the run, silently. | §6.4 append-only store |
| F3 | Budget bypass (custom) | `bin/v5_delores_ui.py:1690-1696, 1490-1501`, `custom_libs/gemma4_server.py:894-897, 914-951` | ERROR | History is sent as JSON **inside a developer message**. The budget manager pins every developer message and trims only user/assistant turns, so the history is never trimmed. It grows until the prompt exceeds `n_ctx` and llama-server rejects the request. The vision pruner and the role guardrail never see it either. | §5 |
| F4 | Duplicate payload | `bin/v5_delores_ui.py:1493-1501` | ERROR | The camera path appends the `system_memory` blob **twice**. Every vision call pays for the whole history two times over. | §5 |
| F5 | Cache invalidation | `bin/v5_delores_ui.py:270-276` (`current_time` via `setdefault`), `custom_libs/timing_utils.py:29-30` | WARN | The first (system) message carries a timestamp that changes every second. llama-server's prompt cache (`cache_prompt: True`, `gemma4_server.py:561`) only reuses a matching prefix, so every call re-processes the whole prompt. Inferred: likely a real contributor to the 18–25 s to first speech. Measure `timings.prompt_n` before and after. | §5.1 (stable prefix) |
| F6 | C10 (schema) | `bin/v5_delores_ui.py:1351-1357, 1518-1521`, `custom_libs/inference_utils.py:97-110` | WARN | Entries do not share one schema. Camera replies have dict `content`, document entries have `role: None` and the full PDF text (up to 30,000 chars), and every entry carries extra keys (`name`, `timestamp`). | §6.2 |
| F7 | Mislabel | `bin/v5_delores_ui.py:1364` | WARN | The PDF analysis reply is wrapped as `<VIDEO_FEED_DATA<...>>`, so the model is told a document summary came from the camera. | §5.2 |
| F8 | L5 / L8 | `bin/v5_delores_ui.py:1661-1663, 1716` | WARN | `messagingInProgress` is a check-then-set busy loop with no lock: two voice inputs can both pass. The user entry is appended before inference, so a failure leaves user, user in history with no failure marker. | §7.1 lanes, §7.2 FAILED |
| F9 | L8 / L6 | `bin/v5_delores_ui.py:1465, 1531-1535, 1471-1529` | WARN | A new daemon thread starts per 5 s camera batch with no in-flight guard. Overlapping calls are built from the same snapshot, and their errors are lost (no try inside `mjpeg_inference`). This is also Steve's greeting-bug hotspot. | §6.1 `submit_video` drop rule |
| F10 | L3 | `custom_libs/gemma4_server.py:364-1804` | WARN | `Gemma4Server` is a god class: 30+ public methods spanning HTTP transport, token budgeting, Context Bank, multimodal, tool routing and lifecycle. The conversation must not be added to it. | §4.4 rule 2 |
| F11 | L4 / L9 | `bin/v5_delores_ui.py:149, 1503-1509` | WARN | Domain data lives in the UI: a hard-coded history path and hard-coded household facts in the camera worker. | `SessionConfig` |
| F12 | Design gap | `bin/v5_delores_ui.py:1335-1366`, `custom_libs/gemma4_server.py:678-750` | INFO | v5 never uses the server's Context Bank. It pastes PDF text into chat history instead. | §7.8 |
| F13 | Design gap | `custom_libs/gemma4_server.py:1218-1259` | INFO | `image_inference` is stateless. Dropped images never reach the conversation (`vision` list now unused, per Andy). | §6.1 `submit_image` |
| F14 | Open question | `custom_libs/gemma4_server.py:1861-1894` | INFO | This file's `__main__` runs warm-up prompts and exits. It doesn't register a Pyro5 daemon. Which launcher registers `Gemma4Server` on the broker? `ConversationService` must be registered in that same daemon. **Resolved 2026-11-25:** `bin/gemma-server.start` (`fb808a6`). Sam is fixing it to build the server with `_config.make_server()`. | Q2 |

Check Model: 4 errors, 7 warnings, 3 info.

---

## 9. Change list for Sam and Steve

Each item is a separate commit. Items 1–6 don't touch any client or frozen method.

| # | Change | Files | Acceptance check | Frozen? |
|---|---|---|---|---|
| 1 | Data types: `TimelineEntry`, `EntryKind`, `Modality`, `EntryStatus`, `SessionConfig`, `TurnEvent`, error classes | `custom_libs/conversation/model.py` | Unit tests: round-trip to dict and back; enum names match §6.2. | No |
| 2 | `IConversationStore` + `JsonlConversationStore` | `custom_libs/conversation/store.py` | T6, T7 | No |
| 3 | `Timeline` + `ConversationSession` (lanes, locks, state machine, deadlines) against a fake gateway | `custom_libs/conversation/session.py` | T1–T5, T9–T12 | No |
| 4 | `PromptAssembler` exactly per §5 | `custom_libs/conversation/assembler.py` | T2, T3, T8 | No |
| 5 | Modality adapters, reusing the existing helpers by import or by moving the static helpers into `custom_libs/conversation/media.py` | `custom_libs/conversation/adapters.py` | T13 | No |
| 6 | `IInferenceGateway` methods on `Gemma4Server` (`complete`, `stream`, `budget`) as one-liners | `custom_libs/gemma4_server.py` | Frozen-signature check T14; existing smoke run unchanged. | Adds methods only |
| 7 | `SessionRegistry` + `ConversationService`, registered as `conversation` in the broker daemon | `custom_libs/conversation/service.py` + `bin/gemma-server.start` (register `conversation` on the same daemon, after `Gemma4Server`) | T1 over a real Pyro5 daemon in-process. | No |
| 8 | Client: voice/text path uses `resume_session` / `submit_text`. Delete the `chat` global use there and the `persist_chat` thread. | `bin/v6_delores_ui.py` (or v5, Q1) | Manual: 10 turns, restart the UI, history continues; T15. | No |
| 9 | Client: camera path uses `submit_video` with `scene` from face ID | same | Steve's greeting acceptance (one greeting per arrival) once PresenceTracker lands. | No |
| 10 | Client: drops use `submit_document` / `submit_image` | same | A PDF question answered from the Context Bank; F7 gone. | No |
| 11 | Import tool: existing `history_0.json` → a new session | `bin/import_chat_history.py` | Entry count matches; dict contents flattened to text. | No |
| 12 | (later) `PostgresConversationStore` | `custom_libs/conversation/store_pg.py` | T6 and T7 pass against PostgreSQL. | No |

---

## 10. How Jules will verify the work

Jules will build a test harness **before** item 3 lands, so each item can be checked as it arrives:

- **FakeLlamaServer:** a stdlib `http.server` that implements `/health`, `/props`, `/slots`, `/tokenize` (deterministic: one token per 4 chars) and `/v1/chat/completions` (canned replies, SSE streaming with configurable delays, an error mode and a hang mode). It **records every request body**. This is how REQ-4 becomes testable: we assert on exactly what history reached the model.
- **In-process Pyro5 daemon** running the real `Gemma4Server` (pointed at the fake) and `ConversationService`.
- `pytest` under `tests/conversation/`. There is no suite today (per Steve); this starts one.

| Test | Proves | Method |
|---|---|---|
| T1 | REQ-3, REQ-4 | Open a session, do 3 text turns, then check that the request recorded for turn 3 contains turns 1–2 as user/assistant messages, in order. |
| T2 | REQ-5 | Interleave text, video, document and tool. The next request contains each as rendered lines (§5.2), in `seq` order. |
| T3 | REQ-8 | Push history past the budget. Oldest pairs are dropped, the first non-developer message is `user`, and the prompt plus `max_tokens` is at most `n_ctx`. |
| T4 | REQ-6 | The fake delays video by 3 s. A text turn started during it streams its first sentence in under 0.5 s. |
| T5 | REQ-10 | 8 threads × 200 `add_event` calls during 5 streaming turns: `seq` values are unique, gap-free and ordered, and the store replay equals memory. |
| T6 | REQ-7 | Kill the broker mid-stream and restart. The session resumes, earlier entries are intact, and the in-flight REPLY is FAILED. |
| T7 | REQ-7 | Truncate the last JSONL line. Load succeeds with a WARN and nothing else is lost. |
| T8 | F5 | Two consecutive requests share a byte-identical first message. |
| T9 | L5 | Fake error mode: the iterator ends with `error`, REPLY is FAILED, and the lane is free (the next turn starts at once). |
| T10 | L7 | Fake hang mode: the turn fails at `turn_timeout_s`, and the lane is free. |
| T11 | REQ-11 | `interrupt` mid-stream: REPLY is INTERRUPTED with exactly `spoken_text`, the fake sees the connection close, and the next prompt renders `[interrupted]`. |
| T12 | §7.1 | A second `submit_video` while one is in flight returns `dropped: True` without calling the fake. |
| T13 | adapters | Each adapter's `prompt_parts` produces the same parts the current server builds for the same input (golden comparison with `video_inference_payload`, `image_inference`, `audio_input_inference`). |
| T14 | REQ-9 | `inspect.signature` of every frozen method is unchanged from `baa6845`. |
| T15 | end to end | The v6 client against the fake: 10 voice turns, restart, and the chat pane repopulates from `get_history`. |

When a test fails, Jules will report the failing assertion, the recorded request body and the element quid involved, and propose the smallest fix in the blueprint's terms.

---

## 11. Open questions for Andy

| # | Question | Default if no answer |
|---|---|---|
| Q1 | Target client: v5 (as asked) or v6 (the newest)? The chat code is nearly identical in both. | v6, with v5 left frozen as a reference |
|  | **Settled 2026-11-25** (Sam's `docs/contracts/backend-contract.md`, D3, accepted by Andy): v6 switches first, and v5 stays frozen as a reference. | |
| Q2 | Which launcher registers `Gemma4Server` in a Pyro5 daemon on the broker? (F14) | Sam adds a small `bin/start_broker` that registers both objects |
|  | **Answered by Andy, 2026-11-25:** `bin/gemma-server.start` is the main launcher. It creates the Pyro5 daemon, and `conversation` is registered there beside `Gemma4Server`. | |
| Q3 | One continuous conversation across all devices (dashboard, kiosk, Nexus 7 share one `session_id`), or one per device? | One per persona, shared by all clients (the design supports both) |
|  | **Answered by Andy, 2026-11-25:** one conversation per device (each device gets its own `session_id`). | |
| Q4 | Retention: keep the whole history forever (trimming only affects what is sent), or archive after N days? | Keep everything. Trimming affects only the prompt. |
|  | **Answered by Andy, 2026-11-25:** keep 12 hours of history, for testing. Entries older than 12 h are dropped. | |
| Q5 | Should FAILED turns ever be shown to the model (for example "you failed to answer that")? | No |
|  | **Settled 2026-11-25** (backend contract D4, accepted by Andy): FAILED turns are never shown to the model. | |
