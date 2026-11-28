# gemma4_server.py: live test report and fix plan

Luther, 2026-11-28. For Andy.

## Summary

I tested the broker, `custom_libs/gemma4_server.py`, against Gemma 4 E2B on the MacBook (`r-mbp:8080`) with a new
harness, `bin/gemma4_server_harness.py`. It ran 33 cases covering every inference function, plus the token budget,
the Context Bank, vision pruning, concurrency and error handling.

**Before the fixes: 26 passed, 6 failed, 1 error** (E2B).
- **Worked well:** plain chat, all three streaming modes, image questions, audio, tool calls that pick a tool,
  history trimming, frame pruning, and concurrent clients.
- **Bugs:** 8, below. Three of them broke features outright:
  - `emote_inference` usually returned an empty reply.
  - Tool routing crashed when no tool applied.
  - Any non-standard error reached the UI as an unreadable Pyro `SerializeError`.

**After the fixes (all six steps, applied the same day at your go-ahead):**

| Model on the Mac | Passed | Failed | What still fails |
|---|---|---|---|
| Gemma 4 **E4B** + projector | **33 / 33** | 0 | nothing |
| Gemma 4 **E2B** + projector | **31 / 33** | 2 | E2B accuracy only: it mishears "banana" from the espeak voice in one audio case, and sometimes gets the ball's direction wrong |

The Pyro5 interface is unchanged: the same 30 exposed methods, with identical signatures, checked against the
committed version.

Raw results:
- E2B: [gemma4_server-harness/20261128-045423/results.md](gemma4_server-harness/20261128-045423/results.md)
- E4B: [gemma4_server-harness/20261128-045444/results.md](gemma4_server-harness/20261128-045444/results.md)

Each folder also has `results.json` and the broker's log.

## How it was tested

- **llama-server:** the Mac's boot service, Gemma 4 E2B + projector, 1 slot, 8192 context, Metal. From zeus it was
  reached through an ssh tunnel (`127.0.0.1:18080` → the Mac's `127.0.0.1:8080`). The service only listens on the Mac
  itself, and I didn't change that.
- **Broker:** started the production way, `bin/gemma-server.start`, with the core persona. The harness calls it
  through a Pyro5 proxy, as the UIs do, so bytes, tuples and generators cross Pyro5 for real.
- **Inputs:** generated, with known answers.
  - A PNG and a JPEG: red circle, blue square, the text "VOID 42".
  - A 6-frame MJPEG clip of a red ball moving left to right.
  - Speech from espeak-ng: "The secret word is banana. The number is forty two."

Rerun it:

```bash
ssh -f -N -L 127.0.0.1:18080:127.0.0.1:8080 python@r-mbp
```

```bash
/python/bin/gemma4_server_harness.py --llama-url http://127.0.0.1:18080
```

`--only image,audio` runs some groups only. The broker listens on port 3091 during the run.

## Bugs

### B1. Structured output comes back empty (high)

**Affects:** `emote_inference`, and the router pass of `function_inference` and `multi_inference`.

**What happens:** whenever a JSON schema constrains the reply (`response_format`), Gemma 4 opens its hidden thinking
channel. `chat_template_kwargs` asks for `enable_thinking: false`, but the model thinks anyway. The thinking runs
until `max_tokens`, so `content` is empty and `finish_reason` is `length`.
- `emote_inference` returned empty content in **8 of 10** calls.
- The router's `json.loads("")` raises.

Plain chat does not think, so only the structured calls are hit. The failure is intermittent, which is why some
harness runs pass these cases.

**Fix:** in `_chat_payload`, when `response_format` is set, add `"thinking_budget_tokens": 0` to the request.
- Measured: **0 of 10** empty, and replies take 0.4–1.1 s.
- `thinking_budget_tokens` is the request field on the Mac's llama.cpp build 12774. Check the same field on the EC2
  build when it's updated.
- Alternative: start llama-server with `--reasoning-budget 0`. That applies to the whole server, and it only helps
  servers started that way, so the per-request fix is better.

### B2. Router crash when no tool applies (high, frozen code)

**Affects:** `function_inference`, `multi_inference`.

**What happens:** when the router's reply isn't valid JSON (B1), `_route` lets the `JSONDecodeError` escape, and the
whole call fails. There's no retry and no fallback to a normal reply. "Tell me a one-sentence joke about cats" fails
this way.

**Fix:**
- B1 removes the cause.
- In `_route`, catch the parse error and fall back to a normal `inference_and_get_response_object` reply.

This is tool-calling code, which is frozen for your rework, so it waits for your go-ahead.

### B3. Errors reach the UI as `SerializeError` (high)

**Affects:** every Pyro5 method.

**What happens:** Pyro5's serpent serializer can only send Python's built-in exception classes. Any other exception
turns into `SerializeError: unsupported serialized class: ...`, and the real message is lost. Seen in this run:
- garbage image bytes → `PIL.UnidentifiedImageError`
- router failure → `json.decoder.JSONDecodeError`

`LlamaServerError` is also a custom class, so llama-server's own errors (overload, context overflow) will reach the
UI the same way. That path didn't come up in this run.

**Fix:** convert exceptions at the Pyro5 boundary, for example a small decorator or `__getattribute__` wrapper on the
exposed methods that re-raises `RuntimeError(f"{type(e).__name__}: {e}")`. Method names and signatures stay the same.

### B4. "No tool" returns the router's JSON instead of a reply (medium, frozen code)

**Affects:** `function_inference` (`response`), `multi_inference` (`content`).

**What happens:** the router schema doesn't require `direct_reply`, so the model usually leaves it out. The code then
falls back to `raw_decision`, so the user gets
`{"call_function": false, "function_name": "none", "arguments": {}}` as the answer.

**Fix:**
- If `direct_reply` is missing or empty, make a normal chat call.
- Or add `direct_reply` to the schema's `required` list. Measured: with `required` plus B1, the router answered the
  cat joke itself.

Frozen code, so it's your call.

### B5. Emote emotions are uninformed (medium)

**Affects:** `emote_inference`.

**What happens:** the model only sees the grammar, not what the fields mean.
- Without the hint, a lottery win came back `neutral` or `angry` (the first value in the list), depending on the
  persona and token limit.
- The statement sometimes reads like notes about the user ("The user has shared a positive event...").

**Fix:** add one line to the request:

> Reply with JSON only: {"emotion": the emotion your reply expresses, one of angry, disgust, fear, happy, neutral,
> sad; "statement": what you say to the user}.

Measured with that line: lottery → happy, broken mug → sad, capital of France → neutral, each with a proper spoken
statement.

### B6. Repetition penalties hurt vision (medium)

**Affects:** `video_inference`, `video_inference_payload`, `image_inference`, `audio_*`.

**What happens:** every endpoint sends `_CHAT_PENALTIES` (repeat 1.15, frequency 0.3, presence 0.3). Describing a
sequence of frames repeats words by nature, so the penalties push the model off the answer.
- Same clip, 6 runs each: left-to-right motion was recognised **2 of 6** times with the penalties and **4 of 6**
  without.
- The harness's `video_inference` case passes or fails from run to run for this reason.

**Fix:** use `_NO_PENALTIES` for the media endpoints. E2B is only moderately good at motion even then. E4B may do
better, but I haven't tested it.

### B7. Every tool call clears the broker's screen (low)

**Affects:** `function_inference`.

**What happens:** after each tool call it runs `clear_console()`, which is `os.system("clear")`.
- It wipes the broker's terminal output, so earlier log lines disappear.
- It starts a shell for every call.
- Under launchd or systemd, with no `TERM` set, it prints `TERM environment variable not set.`

The harness found the clear-screen codes in `broker.log`.

**Fix:** delete the call.

### B8. `multi_inference` logging (low)

**Affects:** `multi_inference`.

**What happens:** it prints the router timing on every call, even without `-d`. Its errors are also labelled
`[SERVER ERROR in function_inference]`.

**Fix:** print the timing only under `debug`, and correct the label.

## Seen while reading, not yet tested (still open)

- **`image_inference` ignores the persona and history:**
  - It sends only the image and prompt, with a fixed `max_tokens` of 512 and no token budget.
  - It adds a literal `<image>` to the text. llama-server places the image itself, so that's just extra text.
- **Audio in history is pruned as camera frames:**
  - Until `_to_server_messages` converts them, audio parts are `image_url` parts.
  - So the vision pruner counts them against the frame budget, and replaces old ones with
    `[ephemeral camera frame pruned]`.
- **Image cost is estimated about 6× too high:**
  - `estimated_tokens_per_image` is 1024.
  - On E2B, 6 frames plus a short instruction used 677 prompt tokens, so about 110 per frame.
  - Effect: history images are over-counted, and more history is pruned than needed.
- **A huge latest message isn't handled:** the newest message is always kept, even when it alone is bigger than the
  context. llama-server then rejects the request, and B3 hides why.

## Not bugs

- **`audio_input_inference` mishears "banana" as "by arna":**
  - E2B misheard the espeak voice when the instruction was a system message, with or without penalties (4 of 4 runs
    each).
  - `audio_inference`, with the instruction in the user turn, heard it correctly, and so did
    `audio_input_inference` after a user turn.
  - So it's model accuracy, not code. A real voice will be a fairer test.
- **Slots:** the docstring's example `slot_map` uses slot ids 0–3. This server has one slot, and it accepted
  `id_slot: 3` without error.

## What worked well before the fixes (E2B on the M1 Pro)

| Area | Result |
|---|---|
| Plain chat (`inference`, `inference_and_get_response_object`) | Correct, thinking really is off, about 0.1–0.2 s for short answers |
| Streaming (`stream_inference`, `stream_sentence_inference`, `stream_dual_inference`) | Correct over Pyro5; abbreviations (Dr., Inc., St.) never split a sentence; token and sentence streams match |
| Images (PNG, JPEG) | Shapes, colours and text read correctly in 1.1–1.5 s |
| Audio (float32, int16, stereo `(2, N)`) | Transcribed correctly in 0.3–0.4 s |
| Tool call that picks a tool | `get_the_time` chosen and answered in about 2.4 s |
| Token budget, Context Bank, telemetry | Correct; oversized files rejected; the model uses a banked file |
| 82-message history | Trimmed to fit 8192 tokens and answered |
| Vision pruning | 5 old frames cut to the limit; still answered correctly |
| 3 clients at once on 1 slot | All answered correctly (llama-server queues them) |

## Fixes applied (2026-11-28)

All in `custom_libs/gemma4_server.py`. No Pyro5 method name, signature or return shape changed.

| # | Change | Fixes | Harness check, after |
|---|---|---|---|
| 1 | `_chat_payload` adds `thinking_budget_tokens: 0` whenever `response_format` is set | B1 | `emote_inference` (both modes) and `function_inference -> no tool` pass on E2B and E4B |
| 2 | Public methods are wrapped by `_pyro_safe_methods`: non-built-in exceptions are re-raised as `RuntimeError("Type: message")`, including errors raised while a stream is being read | B3 | `image_inference garbage bytes` now returns `RuntimeError: UnidentifiedImageError: ...` |
| 3 | `emote_inference` appends a one-line field description to the leading system message (`_EMOTE_FIELD_NOTE`) | B5 | lottery win → `happy` |
| 4 | `image_inference`, `video_inference`, `video_inference_payload` and `audio_inference` use `_MEDIA_PENALTIES` (none). `audio_input_inference` keeps the chat penalties, because it answers a spoken turn in a conversation | B6 | `video_inference` passed 4 of 4 runs on E2B, and on E4B |
| 5 | `function_inference` no longer clears the screen; `multi_inference` prints its router timing only with `debug`, and its errors say `multi_inference` | B7, B8 | `broker console never cleared`: 0 clears |
| 6 | `_route` turns unusable router output into a "no tool" decision with a warning, instead of raising. When `direct_reply` is missing, `_direct_reply` makes a normal chat call | B2, B4 | `function_inference -> no tool` and `multi_inference plain string` reply in prose |

`multi_inference` still returns two shapes, which was already the case and is kept because the interface is frozen:
the message dict after a tool call, and `{"choices": [{"message": ...}]}` when no tool applies. The harness accepts
both.

## Learned while fixing

- **Video questions need the word "frames":** "I am going to show you my camera. Which direction is the ball moving?"
  failed 0 of 3 on both E2B and E4B, through either video function. "These are frames from a short video in order.
  What moves, and in which direction?" passed 3 of 3 on both. The UI's video prompts should say the images are frames
  in order.
- **Video reply length is fixed:** both video functions read `self.max_output_tokens`, which is never set. Replies are
  therefore capped at 128 tokens (`video_inference`) or 150 (`video_inference_payload`).
- **E2B vs E4B:** E4B passed every case, including the espeak "banana" and the ball's direction. E2B sometimes said the
  ball moved "downward". For vision and audio understanding, E4B is clearly the more reliable model. E2B is about
  twice as fast.
