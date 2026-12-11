# Handoff: the gemma4_server framework and its live harness

Luther, 2026-12-10. Written from the current code on branch `version-2` and from the committed harness results.
Nothing was run live for this handoff. Where something is a summary of an older run, the date is given.

---

## 1. What the framework is

Five layers, from client to model:

```
UI / client (v6_void_ui, conversation/client.py, or the harness)
   |  Pyro5
   v
Broker process: bin/gemma-server.start
   ├─ PYRO object "void"          -> Gemma4Server      (custom_libs/gemma4_server.py)
   └─ PYRO object "conversation"  -> ConversationService (custom_libs/conversation/)
   |  HTTP (OpenAI-style /v1/chat/completions)
   v
llama-server (one per host; all hardware tuning lives on its command line)
   v
Gemma 4 GGUF + mmproj projector
```

### 1.1 `custom_libs/gemma4_server.py` (2,042 lines)

- **Role:** this is a hardware-agnostic llama-server client. It never loads a model itself. The file is identical on
  every host. GPU layers, batch sizes, context size and slots belong to each host's llama-server command line.
- **Pyro5 interface:** 30 exposed methods. Their names, signatures and return shapes have been frozen since the
  per-hardware versions, and every fix since 11-28 has been checked against them.
- **Config:** a JSON file passed with `-c`. Only `instruction_path` is required.
  - Defaults: `llama_server_url` http://127.0.0.1:8080; `slot_map` `{"chat":0,"router":1,"vision":2,"emote":3}`;
    `developer_role` "system"; `request_timeout` 600 s; `startup_timeout` 900 s.
  - `gguf_file`, `mmproj_file` and `threads` are accepted and ignored, for compatibility with the old configs.
- **Internal plumbing (not exposed):**
  - `LlamaServerClient`: `props`, `slots`, `tokenize`, `chat`, `chat_stream`, plus `wait_until_ready`.
  - `_chat_payload` builds each request.
  - `_complete` returns an OpenAI `chat.completion` dict, or an iterator of chunk dicts when streaming.
  - `_pyro_safe_methods` (fix B3) wraps every public method. Exceptions that aren't Python built-ins are re-raised
    as `RuntimeError("Type: message")` so they survive Pyro5's serializer, including errors raised mid-stream.
- **Features kept from the old per-hardware servers:**
  - Token Budget Manager.
  - Ephemeral vision pruning.
  - Context Bank: files pinned into the prompt.
  - Sentence streaming for TTS.
  - JSON-schema emote output.
  - Tool calling from `/python/ai_function_lib`.

#### Exposed methods by area

| Area | Methods |
|---|---|
| Chat | `inference` (returns text), `inference_and_get_response_object` (returns the full completion dict) |
| Emotion | `emote_inference` (see 1.2) |
| Streaming | `stream_inference` (token chunks), `stream_sentence_inference` (whole sentences for TTS), `stream_dual_inference` (both) |
| Media | `image_inference`, `video_inference`, `video_inference_payload`, `audio_inference`, `audio_input_inference` |
| Tools (**frozen**) | `function_inference`, `multi_inference` |
| Budget | `configure_token_budget`, `get_effective_n_ctx`, `count_text_tokens`, `count_message_tokens`, `prepare_budgeted_payload`, `get_token_telemetry`, `prune_ephemeral_vision_frames` |
| Context Bank | `add_to_context_bank`, `remove_from_context_bank`, `clear_context_bank`, `get_context_bank_status` |
| Helpers | `system_instruction`, `user_message`, `basic_message`, `get_text_content`, wav helpers, `close` |

**Frozen code:** `ai_function_lib`, `function_inference` and `multi_inference` may be called but not changed without
Andy's OK.

#### Token budget (as of `7f77618690`, 12-01)

- **Context size:** the budget follows llama-server's own `n_ctx` per slot. The old fixed 91,000-token budget and the
  40,000-token file-bank caps are gone. `MAX_N_CTX_SIZE` is only a 1M sanity ceiling, so small hosts stay small
  because their servers report small contexts.
- **Trimming:** `prepare_budgeted_payload` always keeps the system/developer messages, the Context Bank and the
  newest message. It then fills the rest with history, newest first, in user/assistant pairs, and returns
  `(messages, safe_max_tokens, telemetry)`.
- **Vision frames:** each image block is costed at `estimated_tokens_per_image` = 1024. Old frames past the
  frame budget, the active-frame limit or the TTL are replaced with `[ephemeral camera frame pruned]`.

### 1.2 `emote_inference`: current behavior

- **Call:** `emote_inference(messages, max_new_tokens, temperature=0.085, top_p=0.9, stream=False)`.
- **Returns** the raw completion dict, not parsed JSON. The emotion is a JSON string inside
  `choices[0].message.content`:
  `{"emotion": "<angry|disgust|fear|happy|neutral|sad>", "statement": "<what it says to the user>"}`.
  - With `stream=True` it returns an iterator of chunk dicts, and the JSON arrives in pieces.
  - The caller parses it: `json.loads(get_text_content(resp))`.
- **How the request is built:**
  1. The messages are trimmed to the token budget.
  2. `_EMOTE_FIELD_NOTE` is appended to the system message, describing what the two fields mean (fix B5).
  3. `response_format` carries the JSON schema; both fields are required, and the emotion is an enum.
  4. `_chat_payload` adds `thinking_budget_tokens: 0` because `response_format` is set (fix B1).
  5. It uses the "emote" slot, with the chat penalties.
- **Live status:**
  - It passed on the Mac's E4B on 11-28 and 11-29 (lottery win → `happy`; the streamed broken-mug case parses).
  - On the g7e's 12B (12-01) the "lottery win reads as happy" check missed. The persona picked another emotion;
    that's a model choice, not a code fault.
  - The code hasn't changed since `bbe79d6`.

### 1.3 Commits after the harness that changed behavior

| Commit | Date | What changed |
|---|---|---|
| `bbe79d6a71` | 11-28 | Six fixes B1–B8 (section 3) and the harness itself |
| `41d1382e97` | 11-28 | `custom_libs/conversation`: server-side chat sessions (`PYRO:conversation`), JSONL store, assembler, condenser, barge-in. Gemma4Server API unchanged. 9 conversation cases added to the harness, bringing it to 42 |
| `d4dcd00dcb` | 11-29 | v6 moves onto the conversation service. Condenser fixed: the first version lost 11 of 30 rules; after the fix E4B kept 30 of 30. Camera frames are capped at half the context |
| `f524e19b25` | 11-29 | `custom_libs/gemma4_DualServer.py`: a subclass with the same 30 methods. Brain (26B, text) plus senses (12B, media) on two llama-servers; launcher `bin/gemma-dual-server.start`. Adds `--media-url` to the harness |
| `7f77618690` | 12-01 | The budget follows the server's `n_ctx` (above). Adds the g7e 26B config |
| `9d271c5596` | 12-01 | Sentence splitter: titles (Dr., Mr., Prof., e.g.) never end a sentence; Inc., St., Co. and months end one when a usual sentence start follows. `audio_inference` now sends a guide line, then the question, then the sound: the 12B ignored the old order 0/3 and hears the new one 3/3. Perception lane waits for a document summary |

---

## 2. The live harness

### 2.1 What it is

- **File:** `bin/gemma4_server_harness.py` (798 lines).
- **How it runs:**
  - It starts the real broker with `bin/gemma-server.start`, or with `bin/gemma-dual-server.start` when
    `--media-url` is given. The broker runs as a subprocess on a test port, against whichever llama-server you
    point it at.
  - It calls every case through a real Pyro5 proxy, as the UIs do, so bytes, tuples and generators really cross
    Pyro5.
- **Inputs:** generated at run time with known answers, so checks can fail for real.
  - A PNG and a JPEG with a red circle, a blue square and the text "VOID 42".
  - A 6-frame MJPEG clip of a red ball moving left to right.
  - espeak-ng speech: "The secret word is banana. The number is forty two."
- **Output:** a timestamped folder under `research/luther/gemma4_server-harness/` holding `results.md`,
  `results.json` and the broker's log.

### 2.2 How to run it

```bash
ssh -f -N -L 127.0.0.1:18080:127.0.0.1:8080 python@r-mbp
```

```bash
/python/bin/gemma4_server_harness.py --llama-url http://127.0.0.1:18080 --port 3190
```

- **Options:**
  - `--media-url URL`: the second llama-server, which switches the run to the dual server.
  - `--port`: the broker's port for the run (default 3091).
  - `--only image,audio`: runs only some groups, or cases whose names contain those fragments.
  - `--out DIR` and `--name`.
- **Port:** on zeus, use a port other than 3180, because the live `void-broker` holds 3180.

### 2.3 The 42 cases

| Group | Cases |
|---|---|
| Server and budget | props/slots/modalities; `count_text_tokens` + `configure_token_budget`; Context Bank add/reject-oversize/use/remove; `get_token_telemetry` |
| Chat | `inference`; `inference_and_get_response_object` |
| Emote | `emote_inference` (valid JSON, enum value, non-empty statement, lottery → happy); emote `stream=True` (streamed JSON parses, enum value) |
| Streaming | `stream_inference`; `stream_sentence_inference` (abbreviations; since `9d271c5` it only forbids splits after titles); `stream_dual_inference` |
| Image | PNG; JPEG; garbage bytes (must come back as a readable `RuntimeError`) |
| Video | `video_inference`; swapped arguments; `video_inference_v2`; `video_inference_payload` with history |
| Audio | `audio_inference` float32 mono, int16 mono, float32 stereo `(2,N)`; `audio_input_inference`; `audio_input_inference` after a user turn |
| Tools | `function_inference` → tool (`get_the_time`); → no tool; `multi_inference` list, plain string, envelope dict |
| Budget behavior | long history (82 messages) trimmed to fit; vision frames pruned in history; 3 concurrent clients on 1 slot; documented `slot_map` on a 1-slot server |
| Conversation service | open/resume per device; remembers earlier turns; aware of a system event; camera perception in history; document via Context Bank; tool request recorded; barge-in interrupt; oversized message condensed; timeline complete |
| Hygiene | broker console never cleared (B7) |

**Coverage:** 22 of the 24 budget and inference methods are called directly.
- `count_message_tokens` and `prepare_budgeted_payload` are tested only indirectly: every inference call and
  `get_token_telemetry` runs through them, but no case checks their own return values.
- The `LlamaServerClient` methods and the static helpers are also tested only indirectly, through every case.

### 2.4 Results so far

| Run (folder) | Date | Model / host | Cases | Result |
|---|---|---|---|---|
| first run (folder deleted) | 11-28 | E2B, Mac | 33 | 26 pass, 6 fail, 1 error, before the fixes |
| `20261128-045423` | 11-28 | E2B, Mac | 33 | 31/33 (E2B accuracy: "banana" misheard; ball direction) |
| `20261128-045444` | 11-28 | E4B, Mac | 33 | **33/33** |
| `20261128-053625` | 11-28 | E4B, Mac | 42 | **42/42** (conversation cases added) |
| `20261129-154217` | 11-29 | E4B, Mac (tunnel :18090) | 42 | **42/42** |
| not committed | 11-29 | EC2 g6e, 26B + 12B dual | 42 | 40/42 twice (both misses assume an 8K context) |
| not committed | 12-01 | g7e, 12B | 42 | 39/42: the emote persona choice, plus two tests sized for an 8K model (VOID-65) |

Full write-up of the first round: `research/luther/2026-11-28-gemma4_server-test-report.md`.

---

## 3. Bugs found by the harness (11-28) and their fixes in `bbe79d6`

| # | Bug | Fix |
|---|---|---|
| B1 | Gemma 4 opens its thinking channel under `response_format` even with `enable_thinking: false`, so `content` came back empty in 8 of 10 emote calls and router calls | `_chat_payload` adds `thinking_budget_tokens: 0` whenever `response_format` is set: 0 of 10 empty. This is the request field on llama.cpp build 12774; check it when other hosts' builds change |
| B2 | Router crashed (`JSONDecodeError`) when no tool applied | `_route` turns unusable output into a "no tool" decision (frozen code, Andy approved) |
| B3 | Non-built-in exceptions reached the UI as Pyro5 `SerializeError` | `_pyro_safe_methods` re-raises them as `RuntimeError("Type: msg")` |
| B4 | "No tool" returned the router's JSON as the reply | `_direct_reply` makes a normal chat call when `direct_reply` is missing |
| B5 | The emote model saw only the grammar, so a lottery win came back `neutral` or `angry` | `_EMOTE_FIELD_NOTE` describes the fields |
| B6 | Repetition penalties hurt video: ball motion recognised 2 of 6 with them, 4 of 6 without | Media endpoints use `_MEDIA_PENALTIES` (none). `audio_input_inference` keeps the chat penalties |
| B7 | `function_inference` ran `os.system("clear")` on every call | Removed |
| B8 | `multi_inference` printed timing without `-d`, and its errors carried the wrong label | Timing only under debug; label corrected |

---

## 4. Still open in `gemma4_server.py` (checked in the code today)

1. **`image_inference` ignores the persona, history and budget** (`gemma4_server.py:1346`).
   - It sends one user message with a fixed 512 `max_tokens`.
   - It adds a literal `<image>` to the text (line 1365), which is just extra text: llama-server places the image
     itself.
2. **Audio in history is pruned as camera frames.**
   - The pruner counts every `image_url` part.
   - Audio parts are `image_url` until `_to_server_messages` converts them.
3. **Image cost is estimated about 9× too high.**
   - `estimated_tokens_per_image` = 1024 (line 317).
   - Measured on E2B: about 110 tokens per frame.
   - So history images are over-counted, and more history is pruned than needed.
4. **The video reply length is fixed.**
   - Both video functions read `getattr(self, "max_output_tokens", ...)`, which is never set.
   - So `video_inference_payload` caps at 150 tokens (line 1405) and `video_inference` at 128 (line 1460).
5. **A huge newest message isn't handled in `Gemma4Server` itself.**
   - It's always kept, even when it alone is larger than the context.
   - The conversation service's condenser covers this for v6. Direct Pyro5 callers of Gemma4Server are not covered.
6. **`multi_inference` returns two shapes:** the message dict after a tool call, and `{"choices":[{"message":...}]}`
   when no tool applies. This is kept because the interface is frozen; the harness accepts both.

Related Jira: VOID-65 (size the harness checks to the host's context), VOID-66 (thinking mode).

---

## 5. Lessons worth keeping

- **Video prompts must say the images are frames in order.**
  - "Which direction is the ball moving?" failed 0/3 on E2B and on E4B.
  - "These are frames from a short video in order. What moves, and in which direction?" passed 3/3 on both.
- **Model comparison:**
  - E4B passed every case.
  - E2B is about twice as fast but less reliable on vision and audio.
  - The 12B beats E4B on vision (49/56 vs 28/56 on the EC2 test); hearing is undecided.
- **Test with inputs that can fail:** distinct facts and changed scenes, not repetitive demos. The first condenser
  "passed" a repetitive demo while losing 11 of 30 rules.
- **espeak voices:** with the instruction as a system message, E2B misheard "banana". Real voices are a fairer test.

---

## 6. Where things are

| Thing | Path |
|---|---|
| Server | `custom_libs/gemma4_server.py` |
| Dual server | `custom_libs/gemma4_DualServer.py`, `bin/gemma-dual-server.start`, `configs/init.gemma-4-26b-12b-dual.json` |
| Launcher | `bin/gemma-server.start` (registers `void` and `conversation` in one daemon) |
| Conversation framework | `custom_libs/conversation/` (README inside) |
| Harness | `bin/gemma4_server_harness.py` |
| Conversation live check | `bin/conversation_live_check.py --llama-url ...` |
| Offline tests | `tests/conversation`, `tests/dual`, `tests/memory_bank`, `tests/thingino`, `tests/void_time` (343 passed on 12-01; 59 memory tests need `VOID_TEST_DSN`) |
| Reports and runs | `research/luther/2026-11-28-gemma4_server-test-report.md`, `research/luther/gemma4_server-harness/<timestamp>/` |
| Host configs | `configs/init.gemma-4-*.json`; zeus's live broker uses `/python/.config/void/init.gemma-4-e4b-service.json` (not in git) |

**Git:** none of these files has uncommitted changes. The last commit to touch the server or the harness is
`9d271c5596` (12-01).
