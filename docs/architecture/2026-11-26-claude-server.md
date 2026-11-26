# Claude server: a Claude API counterpart to `gemma4_server.py`

**Author:** Jules (Claude, specialized architect). **Date:** 2026-11-26.
**Requested by:** Andy ("draw up the architecture and flow"). **Implementers:** Sam, Steve. **Status:** design for review. No code has been changed.
**Audited:** `custom_libs/gemma4_server.py`, `bin/gemma-server.start` and `docs/contracts/backend-contract.md` on `version-2` at `e2668b8`.
**Related:** `docs/architecture/2026-11-25-conversation-session.md`, `docs/decisions/2026-11-24-three-tier-architecture.md`.

---

## 0. How to read this document

- §1 is the goal and the rules. §2 is the shape. §3 is the method-by-method mapping, which is the core of the work.
- §4 to §6 are the flows (translation, streaming, structured output, tools). §7 is config and the API key. §8 is errors.
- §9 is the change list, split between Sam and Steve, with an acceptance check per item. §10 is how Jules tests it. §11 lists the open questions for Andy.
- Claude API facts in this document come from the current Anthropic Python SDK documentation (SDK `anthropic` 1.x). Model ids are exact strings; never add date suffixes.

## 1. Goal and rules

**Goal (Andy, 2026-11-26):** build `custom_libs/claude_server.py`, a Pyro5 server that does for Claude what `gemma4_server.py` does for Gemma, "building for your API". Functions that don't fit the Claude API, such as audio, are removed.

| # | Requirement | Where it's met |
|---|---|---|
| R1 | A client switches from Gemma to Claude by changing **only the Pyro5 URI**. Method names, argument order and return shapes stay the same for every kept method. | §3, §4.3 |
| R2 | Use the official `anthropic` Python SDK. No raw HTTP, no OpenAI-compatible shims. | §2 |
| R3 | The API key never appears in the repo, in config JSON or in chat. | §7.2 |
| R4 | Drop what doesn't fit: audio and video inference (Andy, 2026-11-26). Still images stay, because Claude takes them natively. | §3 |
| R5 | Voice latency matters: sentences must start streaming fast. | §5, §7.1 |
| R6 | Follow the house rules: don't import `gemma4_server.py` (its module-level `argparse` would run), keep the broker free of GPU and model dependencies, and don't touch the frozen Gemma API. | §2 |

**Claude API facts that shape the design (all checked against the SDK docs):**

1. `system` is a top-level field. There is no `developer` role. `messages` alternate `user` and `assistant`.
2. The last message must be `user`: an assistant-last request is a "prefill", and Claude Opus 5.5 returns a 400 for it.
3. `temperature`, `top_p` and `top_k` return a 400 on Claude Opus 5.5. The frozen signatures keep these parameters but **ignore** them.
4. Thinking is always on for Claude Opus 5.5 (adaptive); `{"type": "disabled"}` is a 400. Depth is set by `output_config.effort` (`low` to `max`; this model defaults to `medium`). **Thinking tokens count against `max_tokens`**, so a client asking for 50 new tokens would get an empty reply. See §4.4.
5. Inputs: text, images and PDFs. No audio, no video. Images go in as `{"type": "image", "source": {"type": "base64", "media_type": ..., "data": ...}}`.
6. Structured output is `output_config={"format": {"type": "json_schema", "schema": ...}}`. The first text block is then valid JSON.
7. A safety decline is an HTTP 200 with `stop_reason == "refusal"`. Always check `stop_reason` before reading `content`. Server-side fallbacks (`betas=["server-side-fallback-2026-07-01"]`, `fallbacks="default"`) retry the request on a fallback model inside the same call.
8. Native tool use exists. Forced `tool_choice` (`any` or `tool`) is a 400 on this model; use `auto`.
9. Prompt caching is a prefix match. Anything that changes per request (a timestamp, the "now" block) must come after the stable prefix.
10. The SDK retries 408, 409, 429 and 5xx itself (2 retries by default) and raises typed errors.

## 2. Structure

### 2.1 Where it runs

```mermaid
flowchart LR
    subgraph Clients
        V6["v6_delores_ui.py"]
        DASH["dashboard / kiosk / Nexus 7"]
    end
    subgraph Broker["Broker host (no GPU)"]
        GL["bin/gemma-server.start<br/>Pyro5 daemon :port"]
        GS["Gemma4Server<br/>objectId: void / gemma4"]
        CL["bin/claude-server.start<br/>Pyro5 daemon :claude_port"]
        CS["ClaudeServer<br/>objectId: claude"]
        ENV[("ANTHROPIC_API_KEY<br/>EnvironmentFile, mode 600")]
    end
    subgraph GPU["GPU tier (EC2)"]
        LS["llama-server"]
    end
    API["Anthropic API<br/>api.anthropic.com"]

    V6 -- "Pyro5 (same method names)" --> GS
    V6 -- "Pyro5 (same method names)" --> CS
    DASH -- Pyro5 --> CS
    GL --> GS
    CL --> CS
    GS -- HTTP --> LS
    CS -- "HTTPS, anthropic SDK" --> API
    ENV -. read at start-up .-> CS
```

Phase 1 runs Claude in **its own launcher and daemon** (`bin/claude-server.start`), so a Claude failure or a missing key can't take Gemma down, and the two can be restarted separately. Phase 2 (after the conversation service lands) registers `ClaudeServer` in the broker daemon as a second gateway for `ConversationService`; see §6.3.

### 2.2 Classes

```mermaid
classDiagram
    direction LR
    class ClaudeServer {
        <<Pyro5 exposed>>
        +inference(messages, max_new_tokens, debug) str
        +inference_and_get_response_object(messages, max_new_tokens, temperature, top_p, stream, debug) dict
        +stream_inference(...) Generator~str~
        +stream_sentence_inference(...) Generator~str~
        +stream_dual_inference(...) Generator~dict~
        +emote_inference(...) dict
        +image_inference(prompt, image_bytes) dict
        +function_inference(...) dict
        +multi_inference(...) dict
        +count_text_tokens(text, add_bos) int
        +count_message_tokens(message) int
        +prepare_budgeted_payload(...) tuple
        +get_token_telemetry(...) dict
        +context bank methods
        +close()
        -_call(slot, messages, max_new_tokens, **extra) Message
        -_stream(slot, messages, max_new_tokens) Iterator~str~
    }
    class ClaudeConfig {
        +build(path)$ ClaudeConfig
        +model_for(slot) str
        +effort_for(slot) str
        +make_server() ClaudeServer
    }
    class MessageTranslator {
        <<pure functions>>
        +normalize(messages) list
        +to_claude(messages, context_bank) (system, messages)
        +image_block(bytes or data_uri) dict
    }
    class ResponseAdapter {
        <<pure functions>>
        +to_chat_completion(Message) dict
        +finish_reason(stop_reason) str
    }
    class SentenceChunker {
        +chunks(token_iter, min_chars) Generator
    }
    class ToolRegistry {
        +load(lib_dir) registry
        +claude_tools() list
        +execute(name, args) result
    }
    class Anthropic {
        <<anthropic SDK>>
        +beta.messages.create()
        +beta.messages.stream()
        +messages.count_tokens()
    }
    ClaudeConfig --> ClaudeServer : builds
    ClaudeServer --> MessageTranslator
    ClaudeServer --> ResponseAdapter
    ClaudeServer --> SentenceChunker
    ClaudeServer --> ToolRegistry
    ClaudeServer --> Anthropic : one shared client
```

**Files:**

| File | Contents |
|---|---|
| `custom_libs/claude_server.py` | `ClaudeServer` (Pyro5-exposed), `ClaudeConfig`, the `if __name__ == "__main__"` smoke test. |
| `custom_libs/claude_messages.py` | `MessageTranslator`, `ResponseAdapter`, `SentenceChunker`. Pure functions with no network calls, so they can be unit-tested. |
| `bin/claude-server.start` | The launcher, modelled on `bin/gemma-server.start` (§7.3). |
| `configs/init.claude-opus-5-5.json` | Example config. No key in it (§7.2). |

`SentenceChunker` and the message normalizer are **copied** from `gemma4_server.py` (`_sentence_chunks`, `_ABBREVIATIONS`, `_SENTENCE_SPLIT_RE`, `_normalize_messages_list`), not imported, because importing `gemma4_server` runs its `argparse` and needs `numpy`. Moving the shared helpers into one module is a later cleanup that would touch the frozen file, so it's left for Andy to schedule.

Pyro5 is thread-pooled. One `anthropic.Anthropic` client is created at start-up and shared by all threads (the SDK client is safe for that).

## 3. Method mapping

**Legend:** KEEP means same signature and same return shape. ADAPT means same signature, different internals or ignored arguments. DROP means the method raises `RuntimeError("[ModalityUnsupported] ...")` so old callers get a clear error rather than an `AttributeError`.

| Gemma4Server method | Verdict | Claude implementation | Notes |
|---|---|---|---|
| `inference(messages, max_new_tokens, debug)` | KEEP | `_call("chat", ...)`, then the text | Returns `str`. |
| `inference_and_get_response_object(messages, max_new_tokens, temperature, top_p, stream, debug)` | ADAPT | `client.beta.messages.create(...)`, then `ResponseAdapter.to_chat_completion` | `temperature` and `top_p` are ignored (fact 3). `stream=True` returns an iterator of OpenAI-style chunk dicts, as today. |
| `stream_inference(...)` | ADAPT | `client.beta.messages.stream(...)`, yielding `text_stream` deltas | Yields `str` deltas. Thinking deltas are never yielded. |
| `stream_sentence_inference(...)` | KEEP | `SentenceChunker` over `stream_inference` | Frozen and used by v5/v6 and the launcher warm-up. |
| `stream_dual_inference(...)` | KEEP | Same, yielding `{"type": "token" or "sentence", "text"}` | |
| `emote_inference(messages, max_new_tokens, temperature, top_p, stream, debug)` | ADAPT | `output_config.format` with the existing emotion schema plus `"additionalProperties": false` | The reply's `content` is the JSON string, as today. With `stream=True`, see §5.3. |
| `image_inference(prompt, image_bytes)` | KEEP | One `image` block plus the prompt text | `unwrap_pyro_bytes`, then detect the media type from magic bytes. Drop the `<image>` tag from the prompt: it's a Gemma template token. |
| `video_inference_payload(...)`, `video_inference(...)` | DROP | `[ModalityUnsupported]` | Andy's call. **Consequence:** the v6 camera path (which calls `video_inference_payload`) keeps pointing at Gemma until a Claude camera flow is designed. If wanted later, frames can go in as `image` blocks (§11, Q2). |
| `audio_inference(...)`, `audio_input_inference(...)` | DROP | `[ModalityUnsupported]` | Claude has no audio input. Audio reaches Claude as transcript text from the voice tier. |
| `function_inference(...)`, `multi_inference(...)` | ADAPT, phase 2 | Native tool use with a manual loop (§6) | Same return dicts. Andy has frozen the tool workflow, so phase 1 ships them as thin wrappers (§6.1). |
| `count_text_tokens(text, add_bos)` | ADAPT | `client.messages.count_tokens` on one user message, cached by text hash | A network call, so results are cached (LRU, 4096 entries). |
| `count_message_tokens(message)` | ADAPT | Same, for one message | |
| `get_effective_n_ctx()` | ADAPT | Returns `max_input_tokens` from config (default 200,000) | This is a **cost cap**, not the model limit (1M). |
| `configure_token_budget(...)`, `prepare_budgeted_payload(...)`, `get_token_telemetry(...)` | ADAPT | Same trimming rules (oldest whole turns first) against `max_input_tokens` | Returns the same telemetry keys. `n_ctx` reports `max_input_tokens`. |
| `add_to_context_bank`, `remove_from_context_bank`, `clear_context_bank`, `get_context_bank_status` | KEEP | Bank documents go into `system` as the second, cached block (§4.2) | |
| `prune_ephemeral_vision_frames(...)` | KEEP | Same rule: only the newest N frames, newer than the TTL, stay in the prompt | Matters more here: every frame is billed. |
| `system_instruction`, `user_message`, `basic_message`, `get_text_content` (static) | KEEP | Unchanged | `get_text_content` works because responses keep the chat-completion shape (§4.3). |
| `close()` | KEEP | `client.close()` | |

**Pyro5 name (R1):** the object is registered as `claude` (config `server_name`), on its own port. Method names and signatures match `Gemma4Server`, so a client swaps by URI: `PYRO:claude@<broker>:3082` in place of `PYRO:void@<broker>:3080`.

**Return shape (R1):** every method that returns a "response object" today returns an OpenAI chat-completion dict, and the v5/v6 clients read `choices[0].message.content`. `ClaudeServer` returns the same shape (§4.3), so client code doesn't change.

## 4. Request flow

### 4.1 One request, end to end

```mermaid
sequenceDiagram
    autonumber
    participant C as Client (v6)
    participant P as ClaudeServer (Pyro5 thread)
    participant T as MessageTranslator
    participant B as Budget
    participant A as Anthropic API

    C->>P: inference_and_get_response_object(messages, 512, 0.085, 0.9)
    Note over P: temperature and top_p ignored (400 on Opus 5.5)
    P->>T: normalize(messages)
    T-->>P: list of role/content dicts
    P->>B: prepare_budgeted_payload(messages, 512)
    B-->>P: trimmed messages, telemetry
    P->>T: to_claude(messages, context_bank)
    T-->>P: system blocks (cached), messages (user-last)
    P->>A: beta.messages.create(model, system, messages, max_tokens = 512 + thinking_headroom, output_config.effort, cache_control, fallbacks)
    A-->>P: Message(stop_reason, content, usage)
    alt stop_reason == "refusal"
        P-->>C: chat-completion dict, content "", finish_reason "content_filter"
    else end_turn / max_tokens
        P->>P: ResponseAdapter.to_chat_completion(message)
        P-->>C: {"choices":[{"message":{"role":"assistant","content":text}, "finish_reason":...}], "usage":{...}}
    end
```

### 4.2 Message translation

`MessageTranslator.to_claude` turns the OpenAI-style messages the clients send today into a Claude request. It is pure and order-preserving.

```mermaid
flowchart TD
    IN["messages from client<br/>(str, JSON str, envelope, list)"] --> N["normalize()<br/>copied from _normalize_messages_list"]
    N --> U["drop keys starting with '_'<br/>(e.g. _timestamp)"]
    U --> S{"role is system<br/>or developer?"}
    S -- yes --> SYS["append text to system parts, in order"]
    S -- no --> PARTS["convert content parts"]
    PARTS --> IMG{"part type"}
    IMG -- "text" --> TXT["text block"]
    IMG -- "image_url data:image/*" --> B64["image block, base64 source"]
    IMG -- "image_url https://" --> URL["image block, url source"]
    IMG -- "image_url data:audio/*" --> DROPA["drop, log a warning"]
    TXT --> MERGE
    B64 --> MERGE
    URL --> MERGE
    DROPA --> MERGE
    MERGE["merge consecutive same-role messages;<br/>drop empty messages"] --> FIRST{"first message<br/>is user?"}
    FIRST -- no --> PADF["prepend user: '(conversation continues)'"]
    FIRST -- yes --> LAST
    PADF --> LAST{"last message<br/>is user?"}
    LAST -- no --> PADL["append user: 'Please continue.'<br/>(prefill is a 400)"]
    LAST -- yes --> OUT
    PADL --> OUT
    SYS --> SYSOUT["system = [persona block, cache_control]<br/>+ [context bank block, cache_control]<br/>+ [other system text]"]
    SYSOUT --> OUT["(system, messages)"]
```

**Cache layout.** The first system message from the client (the persona instructions file) becomes the first `system` block, with `cache_control: {"type": "ephemeral"}`. The context bank, if it isn't empty, is the second cached block. Any later system or developer messages go after them, uncached. This is the same layout as §5 of the conversation-session design, so the two fit together.

**Warning, carried over from that design's finding F5:** a client that puts the current time inside the persona text invalidates the cache on every call. On Claude this costs money as well as latency. The persona block must hold no timestamps; the "now" line goes in the last user message.

### 4.3 Response shape

`ResponseAdapter.to_chat_completion(message)` returns:

```json
{
  "id": "msg_...",
  "object": "chat.completion",
  "model": "claude-opus-5-5",
  "choices": [{"index": 0,
               "message": {"role": "assistant", "content": "<all text blocks joined>"},
               "finish_reason": "stop"}],
  "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0,
            "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0},
  "claude": {"stop_reason": "end_turn", "stop_details": null, "request_id": "req_..."}
}
```

| Claude `stop_reason` | `finish_reason` |
|---|---|
| `end_turn`, `stop_sequence` | `stop` |
| `max_tokens` | `length` |
| `tool_use` | `tool_calls` |
| `refusal` | `content_filter` (content is `""`; `claude.stop_details` carries the category) |
| `pause_turn` | handled inside the server, never returned |

Only `text` blocks become `content`. `thinking` blocks are never shown to clients. `prompt_tokens` is `input_tokens + cache_read_input_tokens + cache_creation_input_tokens`, so the budget telemetry stays honest.

### 4.4 Token sizing

- **`max_tokens` sent = `max_new_tokens` + `thinking_headroom_tokens`** (config, default 2,048). Without this, `max_new_tokens=50` would be spent on thinking and the reply would be empty.
- Reply length is set by the persona prompt ("answer in one to three sentences"), not by `max_tokens`. `max_tokens` is only a safety ceiling.
- If `max_new_tokens + headroom` exceeds 16,000, the server uses the streaming call internally and `get_final_message()`, which avoids HTTP timeouts (the SDK requires streaming for large outputs).
- `max_input_tokens` (default 200,000) caps the prompt for cost. The trimming rule is unchanged: oldest whole turns first, never mid-turn.

## 5. Streaming

### 5.1 Sentence streaming for TTS

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant P as ClaudeServer
    participant K as SentenceChunker
    participant A as Anthropic API
    participant TTS as TTS / face

    C->>P: stream_sentence_inference(messages, 512, ...)
    P->>A: beta.messages.stream(..., effort = "low")
    activate A
    Note over A: adaptive thinking first (not streamed to client)
    loop text_stream deltas
        A-->>P: "Right, ", "then. ", "The camera..."
        P->>K: delta
        K-->>P: sentence when a boundary is found
        P-->>C: yield "Right, then."
        C->>TTS: speak sentence
    end
    A-->>P: message_stop (stop_reason)
    deactivate A
    P->>K: flush
    K-->>P: final tail
    P-->>C: yield tail
    alt stop_reason == "refusal" mid-stream
        Note over P,C: already-spoken text stays spoken, and the server logs the category and stops
    end
```

- Pyro5 sends generator results to the client item by item (iterator streaming), as it does for Gemma today.
- **Latency:** time to first sentence is roughly the thinking time plus the first sentence. The `chat` slot uses `effort: "low"` by default (§7.1); Jules will measure this in test T10.
- **Barge-in:** if the client stops iterating, the server leaves the `with` block, which closes the HTTP stream. Output already generated is still billed.

### 5.2 Request lifecycle and errors

```mermaid
stateDiagram-v2
    [*] --> Translating
    Translating --> Rejected: bad input [BadRequest]
    Translating --> Sending
    Sending --> Retrying: 429 / 5xx / connection (SDK, up to max_retries)
    Retrying --> Sending
    Retrying --> Failed: retries exhausted [RateLimited] / [Upstream]
    Sending --> Streaming: stream opened
    Sending --> Done: non-streaming reply
    Streaming --> Streaming: text delta
    Streaming --> Done: message_stop
    Streaming --> Aborted: client stopped iterating
    Done --> Refused: stop_reason == refusal (after fallbacks)
    Done --> Truncated: stop_reason == max_tokens
    Done --> Completed: end_turn
    Refused --> [*]
    Truncated --> [*]
    Completed --> [*]
    Aborted --> [*]
    Failed --> [*]
    Rejected --> [*]
```

### 5.3 `emote_inference` with `stream=True`

Structured output and streaming can be combined, but the emotion JSON is only valid once complete. With `stream=True` the server yields OpenAI-style chunk dicts of the JSON text as it arrives (same as today); clients that need the parsed emotion should use `stream=False`.

## 6. Tool use

### 6.1 Phase 1: thin wrappers (Andy has frozen the tool workflow)

`function_inference` and `multi_inference` load the same `ai_function_lib` registry (`ToolRegistry`, a copy of `_load_ai_function_lib`) and keep the same return dicts. Internally they use Claude's native tool use rather than Gemma's JSON-schema router, because forcing a JSON "routing" reply through Claude is slower and worse than letting it call a tool.

### 6.2 The tool loop

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant P as ClaudeServer
    participant R as ToolRegistry
    participant A as Anthropic API

    C->>P: function_inference(messages, ...)
    P->>R: load(lib_dir)
    R-->>P: tools [{name: "file__fn", description, input_schema, strict: true}]
    loop at most max_tool_rounds (default 4)
        P->>A: beta.messages.create(tools, tool_choice auto, messages)
        A-->>P: Message
        alt stop_reason == "tool_use"
            P->>R: execute(each tool_use block)
            R-->>P: result or error
            P->>P: append assistant content, then one user message with ALL tool_result blocks (is_error on failure)
        else end_turn
            P-->>C: {"called", "status", "function_name", "arguments", "result", "response"}
        end
    end
```

- **Tool names:** Claude tool names allow letters, digits, `_` and `-`, so `file.function` is mapped to `file__function` and back.
- **Schemas:** each registry entry's argument properties become `input_schema` with `"additionalProperties": false` and `strict: true`.
- **Inputs:** always `json.loads` / dict access on `tool_use.input`, never string matching.
- **Parallel calls:** all `tool_result` blocks for one assistant turn go back in a single user message.
- **Return dict:** the first tool call's name, arguments and result fill the existing keys; `response` is the final text. `synthesize_response=False` stops after the first tool runs.

### 6.3 Phase 2: Claude as a conversation gateway

`ConversationService` calls three internal gateway methods on `Gemma4Server` (`complete`, `stream`, `budget`; contract §5). `ClaudeServer` implements the same three, so a persona can be bound to either model. That is a contract change (a `provider` field on the session config) and waits until build step 7 of the conversation work.

## 7. Configuration

### 7.1 Config file (`configs/init.claude-opus-5-5.json`)

```json
{
  "instruction_path": "/python/configs/instructions.txt",
  "server_name": "claude",
  "port": 3082,
  "model": "claude-opus-5-5",
  "model_map":  {"chat": null, "vision": null, "emote": null, "router": null},
  "effort_map": {"chat": "low", "vision": "low", "emote": "low", "router": "medium"},
  "thinking_headroom_tokens": 2048,
  "max_input_tokens": 200000,
  "max_tool_rounds": 4,
  "fallbacks": "default",
  "request_timeout": 120,
  "max_retries": 2,
  "api_key_env": "ANTHROPIC_API_KEY"
}
```

- `model` is the default for every slot. `model_map` overrides it per slot (`null` = use `model`). Valid current ids: `claude-opus-5-5` (default), `claude-sonnet-5-5`, `claude-haiku-5-5`. Choosing a cheaper model for a slot is Andy's call (§11, Q1).
- `effort_map` sets `output_config.effort` per slot. `low` keeps voice replies fast; `router` gets `medium` because tool choice benefits from more thought.
- `fallbacks: "default"` turns on server-side refusal fallbacks (fact 7). Set it to `null` to turn them off.
- `request_timeout` is in seconds (Python SDK).

### 7.2 The API key

```mermaid
flowchart LR
    A["Andy creates a key<br/>in the Claude Console"] --> F["/etc/void/claude.env<br/>ANTHROPIC_API_KEY=...<br/>owner python, mode 600"]
    F --> L["bin/claude-server.start<br/>(systemd EnvironmentFile=,<br/>or: set -a; . claude.env)"]
    L --> E["os.environ[api_key_env]"]
    E --> S["anthropic.Anthropic()<br/>reads the env var itself"]
    S -. never .-> X["repo, config JSON,<br/>logs, chat"]
```

- The server never reads the key from config JSON, never logs it, and never passes `api_key=` explicitly: `anthropic.Anthropic()` resolves `ANTHROPIC_API_KEY` (or an `ant auth login` profile) itself.
- At start-up the launcher checks that a credential exists and exits with a clear message if not. It prints only whether a key was found, never any part of it.
- The key file is outside the repo. `.gitignore` already covers secrets, and the secrets audit (Bethany's queue) should add `claude.env`.
- Andy should set a monthly spend limit on the key in the Console (§11, Q3).

### 7.3 Launcher (`bin/claude-server.start`)

The same shape as `bin/gemma-server.start` after Sam's fixes: parse `-c config.json` and `-d`, build with `ClaudeConfig.build(path).make_server()`, warm up with one `stream_sentence_inference` call (a failed warm-up is logged and the server starts anyway), register `objectId=server_name` on `Pyro5.api.Daemon(host="0.0.0.0", port=port)`, print `PYRO:{server_name}@{hostname.lower()}:{port}`, then `requestLoop()`. It has its own `argparse` and doesn't import `gemma4_server`.

Security, as for Gemma: the daemon has no Pyro5 auth, so the port must stay closed to the internet. This matters more here, because anyone who can reach the port spends Andy's API money.

## 8. Errors

SDK exceptions are caught most-specific-first and re-raised as `RuntimeError` with a bracketed code, so the code survives Pyro5 serialization (the same convention as contract §3.7).

| SDK exception | Code | Client action |
|---|---|---|
| `anthropic.BadRequestError` | `[BadRequest]` | Bug: log the request shape (never the key). |
| `anthropic.AuthenticationError`, `PermissionDeniedError` | `[AuthFailed]` | Check the key on the broker. |
| `anthropic.NotFoundError` | `[ModelNotFound]` | Check the `model` id in config. |
| `anthropic.RateLimitError` | `[RateLimited]` | Retry after `retry-after`. The SDK has already retried. |
| `anthropic.APIStatusError` (5xx) | `[Upstream]` | Retry later. |
| `anthropic.APIConnectionError`, `APITimeoutError` | `[Network]` | Check broker egress. |
| unsupported method | `[ModalityUnsupported]` | Don't call it on Claude. |

Every call logs `request_id`, model, effort, `usage` (including cache reads) and latency at debug level, so costs and cache hits can be checked.

## 9. Change list

Each item is one commit on `version-2` with a `[Sam]` or `[Steve]` subject, and is checked by Jules's tests (§10) before the next item that depends on it.

| # | Owner | Item | Files | Acceptance check | Depends on |
|---|---|---|---|---|---|
| C1 | Sam | Add `anthropic` (1.x) to the broker's requirements; `ClaudeConfig` with `build`, `model_for`, `effort_for`, `make_server`; start-up credential check | `custom_libs/claude_server.py`, requirements file | T1, T2 | none |
| C2 | Sam | `MessageTranslator` (normalize, roles, system blocks with cache control, image blocks, merge, user-first, user-last) and `ResponseAdapter` | `custom_libs/claude_messages.py` | T3, T4, T5 | none |
| C3 | Sam | Text calls: `inference`, `inference_and_get_response_object` (incl. `stream=True` chunks), `stream_inference`, `stream_sentence_inference`, `stream_dual_inference`; `_call` / `_stream` with token sizing (§4.4), fallbacks and error mapping (§8) | `custom_libs/claude_server.py` | T6, T7, T8, T9 | C1, C2 |
| C4 | Sam | Launcher and example config | `bin/claude-server.start`, `configs/init.claude-opus-5-5.json` | T10 (live smoke) | C3 |
| C5 | Steve | Vision: `image_inference` (media type from magic bytes), `prune_ephemeral_vision_frames`; `[ModalityUnsupported]` stubs for the two video methods | `custom_libs/claude_server.py`, `claude_messages.py` | T11 | C2, C3 |
| C6 | Steve | `emote_inference` with structured output (emotion schema + `additionalProperties: false`) | `custom_libs/claude_server.py` | T12 | C3 |
| C7 | Steve | Token and context methods: `count_text_tokens`, `count_message_tokens` (cached), `get_effective_n_ctx`, `configure_token_budget`, `prepare_budgeted_payload`, `get_token_telemetry`, context bank; `[ModalityUnsupported]` stubs for the two audio methods | `custom_libs/claude_server.py` | T13, T14 | C3 |
| C8 | Sam | Phase 2 tools: `ToolRegistry`, the tool loop, `function_inference` and `multi_inference` (§6) | `custom_libs/claude_server.py` | T15 | C3, Andy's go on the tool rework |
| C9 | Sam | Phase 2 gateway methods (`complete`, `stream`, `budget`) for `ConversationService` | `custom_libs/claude_server.py` | conversation tests T1–T15 against Claude | conversation build step 7 |

C1–C4 (Sam) and C5–C7 (Steve) can run side by side once C2 and C3's `_call`/`_stream` exist. Steve's items touch only methods Sam doesn't.

## 10. How Jules will verify the work

- **No API cost in unit tests.** `ClaudeServer.__init__` takes an optional `client=` argument. Tests pass a fake client that records each request and replays canned `Message` objects and stream events. Nothing calls the real API unless `CLAUDE_LIVE_TESTS=1` and a key are set.
- **Location:** `tests/claude/`, pytest, plus an in-process Pyro5 daemon for the round-trip tests.

| Test | Checks |
|---|---|
| T1 | Config builds from the example file; `model_for` / `effort_for` fall back to defaults; no key is read from JSON. |
| T2 | With no credential, the launcher exits non-zero with a message that contains no key material. |
| T3 | `developer` and `system` messages become top-level `system`; the first block carries `cache_control`; no `developer` role reaches the request. |
| T4 | Assistant-first and assistant-last inputs are padded; consecutive same-role messages are merged; `_timestamp` keys are removed; audio data URIs are dropped. |
| T5 | `ResponseAdapter` output passes `Gemma4Server.get_text_content`; refusal maps to `content_filter` with empty content. |
| T6 | No request ever contains `temperature`, `top_p`, `top_k`, `stop` or a `thinking` setting other than adaptive. |
| T7 | `max_tokens` sent equals `max_new_tokens + thinking_headroom_tokens`; above 16,000 the streaming path is used. |
| T8 | `stream_sentence_inference` over a fake stream yields the same sentences `Gemma4Server` yields for the same deltas. |
| T9 | Each SDK exception maps to its bracketed code (§8). |
| T10 | Live, opt-in: launcher starts, warm-up streams a sentence, a Pyro5 client gets a reply; logs show `cache_read_input_tokens > 0` on the second identical call; time to first sentence is recorded. |
| T11 | JPEG, PNG and WebP bytes (serpent-wrapped) produce one `image` block with the right `media_type`; video methods raise `[ModalityUnsupported]`. |
| T12 | `emote_inference` returns JSON that parses and validates against the emotion schema. |
| T13 | Token counts are cached (a second identical call makes no API request); trimming removes whole turns only. |
| T14 | Every kept method has the same name and parameter list as `Gemma4Server` (signature diff); audio and video methods raise `[ModalityUnsupported]`. |
| T15 | Tool loop: a fake two-round tool conversation returns the same dict keys as Gemma's `function_inference`; all `tool_result` blocks go back in one message; a failing tool returns `is_error: true`. |

## 11. Open questions for Andy

| # | Question | Default if no answer |
|---|---|---|
| Q1 | Model per slot: Claude Opus 5.5 everywhere, or a cheaper model (Claude Sonnet 5.5 or Claude Haiku 5.5) for some slots, such as `emote` or images? | Claude Opus 5.5 everywhere; it's a config change later. |
| Q2 | Video is dropped, as you suggested, so the v6 camera stays on Gemma. Do you want a Claude camera flow later (sampled frames as images, about 4 per call)? | No; revisit after phase 1. |
| Q3 | Spending ceiling: what monthly limit should the API key have in the Console? | None set by us; Andy sets it when creating the key. |
| Q4 | Where does the key live on the broker? | `/etc/void/claude.env`, mode 600, loaded by the launcher; never in chat or the repo. |
| Q5 | Should Claude get its own port and launcher (phase 1), or share the Gemma daemon now? | Own launcher and port (3082; 3081 is taken by the gemma-4-12b config) in phase 1. |
