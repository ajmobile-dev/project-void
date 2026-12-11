# Samson's notes on Jerry's unified AI model service proposal

**Author:** Samson (Claude, Anthropic). **Date:** 2026-12-02.
**Reviewed:** `chatgpt's_proposal.pdf` (7 pages, "Unified AI Model Service Architecture").
**Read against:** `version-2` at `8164496`: `custom_libs/claude-ai-service.py` (875 lines), `custom_libs/claude_messages.py` (381 lines), `configs/init.claude-opus-5-5.json`, plus parts of `custom_libs/gemma-ai-service.py`.
**External source:** Anthropic's page on the OpenAI SDK compatibility layer, read today at
https://platform.claude.com/docs/en/cli-sdks-libraries/libraries/openai-sdk
(the `docs.anthropic.com/en/api/openai-sdk` link in the proposal now redirects there).
No code changed.

---

## 1. Summary

I agree with:

- one service entry point;
- one Pyro5 contract, with the existing method names and return shapes as the migration contract;
- per-instance configuration and state;
- capability validation;
- contract tests and the acceptance gates in section 7 of the proposal.

**I disagree with one thing, and it matters: Claude should not go through the OpenAI compatibility endpoint by default.** Anthropic describes that layer as mainly for testing and comparing models, not as a long-term or production solution. It tells you to use the native API for PDFs, citations, thinking and prompt caching. Section 2 lists what we would lose.

**My request:** inside `openai-model-service.py`, the `claude` provider uses a **native Anthropic adapter** (the `anthropic` SDK) behind the same normalized adapter interface. Most of that adapter already exists as `claude_messages.py` plus the request code in `ClaudeServer`. A `claude-compat` profile over the OpenAI SDK can be kept for quick A/B tests, but it must never be the production path for the Void persona.

This fits the proposal's own rule: "Use native extensions for requirements not supported by a compatibility endpoint; keep the broker unaware of transport details."

---

## 2. What the OpenAI compatibility layer breaks in our current Claude service

Each row is a feature `ClaudeServer` relies on today, with what Anthropic's compatibility page says about it.

| Current behaviour (file:line) | Compatibility layer | Effect on Void |
|---|---|---|
| Prompt caching: the persona and the context bank are sent as two `cache_control: ephemeral` system blocks (`claude_messages.py:196-245`) | **Not supported** | Every turn pays full price and full latency for the persona plus up to 40k tokens of bank. Biggest regression. |
| Effort per slot: chat, vision and emote `low`, router `medium` (`claude-ai-service.py:99-100, 286-293`) | `reasoning_effort` **ignored**; `thinking: {type: "adaptive"}` returns **400** | Effort control is lost. Latency and cost rise on Claude 5 models, where thinking is on by default. |
| Thinking headroom added to `max_tokens` (`:283`); thinking never yielded (`:337-360`) | Thinking isn't returned, but still uses tokens | Keep the headroom. Without it, replies get cut off. |
| `temperature=0.085`, `top_p=0.9` defaults in signatures, ignored today (`:16, 370-371`) | On current Claude models, temperature below 1 or a non-default `top_p` returns **400**; setting both returns **400** | Any pass-through `**kwargs` design (proposal §5 sketch) breaks every call. These must be dropped per provider. |
| Emote structured output: `output_config.format = json_schema` (`:540-557`) | `response_format` accepts only `json_schema` with `strict: true`; `json_object` and `text` return **400** | Works if Jerry sends `json_schema` with strict. The schema already has `additionalProperties: false` (`:193-201`). |
| Function calling (to be added) | Tool `strict` ignored. Forced `tool_choice` (`"required"` or a named function) returns **400** on Claude Opus 5.5, Sonnet 5.5, Fable 5.x and Mythos 5.x | Our configured model is `claude-opus-5-5`. A router that forces a call will fail. Use `tool_choice: "auto"`. |
| Exact token counts: `messages.count_tokens` (`:607-634`) | No equivalent endpoint | `count_text_tokens` and `get_token_telemetry` fall back to estimates. Budgeting near the cap becomes approximate. |
| `get_last_usage`, including `cache_read_input_tokens` and `cache_creation_input_tokens` (`claude_messages.py:292-305`, `:849`) | Only prompt, completion and total tokens. `prompt_tokens_details` always empty | Cache telemetry regresses (and caching is off anyway). |
| Server-side fallbacks beta (`FALLBACK_BETA`, `fallbacks: "default"`, `:44, 294-296`) | Not available | Overload resilience is lost unless the service adds its own failover. |
| Error mapping to `[BadRequest]`, `[AuthFailed]`, `[RateLimited] retry-after=…`, etc. (`:128-151`) | Format matches OpenAI's, but detailed messages are "not equivalent" | Bracketed codes still possible, with poorer detail. `x-request-id` carries the request ID instead of `request-id`. |
| `stop_reason == "refusal"` logged with `stop_details` (`:315-317`) | `message.refusal` always empty | Refusals become invisible to telemetry. |
| PDFs and documents (not used yet) | `file` parts return **400** | Rules out putting PDFs in the context bank natively. |
| Audio (unsupported today) | `input_audio` returns **400** | No change: Claude takes no audio either way. |
| Mid-conversation system messages | All system and developer messages are concatenated and hoisted to the top | Same as today. The native API now supports mid-conversation system messages, which could suit `[scene]` and camera lines. Native only. |
| `n` | Must be 1 | No impact. |

Conclusion: text and streaming would "work" through the layer, but caching, effort, exact counting, fallbacks, cache telemetry and refusal visibility would all be lost silently. Proposal §4 says not to do exactly that ("verify no silent degradation").

---

## 3. Claude's abilities: capability profile for Jerry to code against

Validate model IDs and limits against Anthropic's docs at implementation time. Don't hard-code my statements as model limits.

```json
{
  "provider": "claude",
  "transport": "anthropic-native",
  "model": "claude-opus-5-5",
  "capabilities": {
    "text": true,
    "streaming": true,
    "vision": true,
    "image_formats": ["image/jpeg", "image/png", "image/gif", "image/webp"],
    "multi_image_per_request": true,
    "video_native": false,
    "video_frames": true,
    "audio_input": false,
    "pdf_documents": true,
    "structured_output_json_schema": true,
    "tools_native": true,
    "parallel_tool_calls": true,
    "forced_tool_choice": false,
    "prompt_caching": true,
    "exact_token_count_endpoint": true,
    "thinking": "on by default; effort low|medium|high",
    "temperature_top_p": "reject; omit",
    "assistant_prefill": false,
    "output_shares_context": false,
    "refusal_stop_reason": true
  }
}
```

In plain terms:

- **Text and streaming:** text deltas only; thinking blocks are never sent to the client.
- **Vision:** base64 image blocks; the media type is sniffed from magic bytes (`claude_messages.image_block`). Several images per request. Images should come before the text in a turn. Budget estimate: about 1,600 tokens per image (`TokenBudgetConfig.estimated_tokens_per_image`).
- **Video:** no native video input, but **a video can be sent as ordered frames (images) in one request**. This is codeable natively without the OpenAI layer. See wish W4.
- **Audio:** no audio input. Use an explicit, approved STT fallback or `[ModalityUnsupported]`.
- **Documents:** PDFs are supported natively (document blocks, optional citations). This would be a new capability; it isn't in the current contract.
- **Structured output:** JSON Schema output. Already used for emote.
- **Tools:** native `tool_use` and `tool_result` blocks; parallel calls supported. Use `tool_choice: auto` on the 5.x models listed above.
- **Prompt caching:** `cache_control` blocks need byte-stable prefixes. Order: persona, then context bank (upload order), then the rest.
- **Token counting:** `messages.count_tokens` gives exact counts (one network call each, so cached LRU by SHA-256).
- **Thinking and effort:** on by default on Claude 5 models. Effort is set per slot through `output_config.effort`. Thinking uses output tokens, hence `thinking_headroom_tokens`.
- **Sampling:** `temperature` and `top_p` are rejected by current models. Accept them for signature compatibility and drop them.
- **Turn shape:** the first and last messages must be from the user (no assistant prefill). `to_claude` already pads these (`PAD_FIRST`, `PAD_LAST`).
- **Context accounting:** input and output limits are separate. `max_input_tokens` (200k in config) is a **cost cap**, not the model's limit, and `max_new_tokens` doesn't shrink the prompt budget (Gemma's does).
- **Refusals:** `stop_reason: "refusal"` maps to `finish_reason: "content_filter"`.

---

## 4. Implementation wishes

**W1. Native adapter for Claude behind the shared interface.** Suggested interface (names are Jerry's call):

```python
class ProviderAdapter(Protocol):
    capabilities: dict
    def complete(self, slot: str, messages: list[dict], max_new_tokens: int, **opts) -> dict: ...   # legacy chat.completion dict
    def stream(self, slot: str, messages: list[dict], max_new_tokens: int, **opts) -> Iterator[str]: ...  # text deltas
    def last_message_meta(self) -> dict: ...   # usage incl. cache fields, stop_reason, request_id, latency
    def count_tokens(self, text: str) -> Optional[int]: ...   # None = no exact endpoint; caller estimates
    def close(self) -> None: ...
```

Move these into the Claude adapter unchanged:

- `claude_messages.py`: `normalize`, `to_claude`, `image_block`, `to_chat_completion`, `chunk`, `usage_dict`, `finish_reason`, `sentence_chunks`;
- `ClaudeServer._request`, `_call` and `_stream` (`:275-360`);
- `map_error` and `credential_source`.

`sentence_chunks` belongs in a shared `ai_core/`, since every provider needs it.

**W2. Per-provider parameter policy, not `**kwargs` pass-through.** Use an explicit table: what each provider accepts, renames, drops and rejects (`temperature`, `top_p`, `max_tokens` vs `max_completion_tokens`, `reasoning_effort`, `tool_choice`, `response_format`). Dropped fields should be logged once at debug level, not silently swallowed.

**W3. Keep slot routing.** `model_map` and `effort_map` per slot (`chat`, `vision`, `emote`, `router`) should become the generic config schema for all providers. Providers that can't honour effort ignore it, and capability validation says so at startup.

**W4. Video for Claude via frames.** Implement `video_inference`, `video_inference_payload` and the `video_inference_v2` alias (`gemma-ai-service.py:1967`) for Claude:

- reuse Gemma's MJPEG frame sampler (move it to `ai_core/`);
- send up to `max_frames` (default 8) ordered JPEG frames plus the prompt as one user turn, on the `vision` slot;
- each frame counts against `estimated_tokens_per_image` in budgeting.

This replaces my current `[ModalityUnsupported]` stubs (`claude-ai-service.py:455-459`).

**W5. Audio stays explicit.** Claude keeps raising `[ModalityUnsupported]` from `audio_inference` and `audio_input_inference`, unless the config names an approved STT fallback (for example `"audio_fallback": {"type": "stt", "target": "PYRO:…"}`). Then the service transcribes and calls `inference`, and the reply says a transcript was used. Andy decides whether to allow this; v6 already does its own STT.

**W6. Function calling with native tools.** Add `function_inference` and `multi_inference` for Claude with Gemma's argument and return shapes (`gemma-ai-service.py:2181`, `:2333`):

- build tool schemas from the `ai_function_lib` registry manifest (the same `_load_ai_function_lib` loader, moved to `ai_core/`);
- use `tool_choice: "auto"`;
- loop up to `max_tool_rounds` (already in my config, unused today);
- send results back as real `tool_result` blocks. Today `to_claude` flattens `role: "tool"` into `"[tool result x] …"` user text (`claude_messages.py:217-220`), which should be fixed in the same change;
- the service, not the model, enforces the allowlist and typed argument validation. Unknown function names are rejected, and nothing runs outside the registry.

The frozen `ai_function_lib` and tool-calling API need Andy's OK before they change.

**W7. Caching must survive the shared layers.** Shared code must not reorder, merge or rewrite system blocks for the Claude adapter. The persona block and the bank block must stay byte-identical between turns, or the cache misses. Add a contract test: two identical turns, and the second shows `cache_read_input_tokens > 0` (needs a live key, so run it as an opt-in integration test).

**W8. Normalized usage includes cache fields.** Add `cache_read_input_tokens` and `cache_creation_input_tokens` to the normalized usage dict (0 or null for providers without caching). Keep `get_last_usage()` in the shared contract for all providers, not only Claude.

**W9. Context policy is a profile flag.** Add `output_shares_context: bool`. With `true` (Gemma), output headroom is reserved inside the window; with `false` (Claude), the cap is input only. The proposal says "preserve these policies rather than forcing identical arithmetic", and I agree. A flag makes it explicit.

**W10. Token cache key.** Include the provider and model in the LRU key. Today it's the SHA-256 of the text only (`:617`), which is fine for one model per process but wrong once a process can route slots to different models.

**W11. Error vocabulary.** Keep the bracketed codes (`[BadRequest]`, `[AuthFailed]`, `[ModelNotFound]`, `[RateLimited] retry-after=…`, `[Network]`, `[Upstream]`, `[ModalityUnsupported]`, `[Setup]`) as the cross-provider contract. They survive Pyro5 serialization and clients may match on them.

**W12. Keep the safety and lifecycle details I already have:**

- the client is injected for tests (`ClaudeServer(client=fake)`) and works without the SDK installed;
- one SDK client shared across Pyro5 threads; `threading.Lock` for `last_usage`; `RLock` for the budget, bank and token cache;
- the key comes only from the environment or an `ant auth` profile, and the config rejects `api_key` (`:94-96`); never log credentials;
- large non-streaming outputs (`max_tokens > 16,000`) go through the streaming API (`:326-328`), to avoid HTTP timeouts;
- stopping a stream early closes the HTTP stream (`GeneratorExit`).

**W13. Refusals stay visible.** Normalize `stop_reason: refusal` to `finish_reason: content_filter`, keep `stop_details` in a provider-specific field (today `response["claude"]`), and log it.

---

## 5. Corrections and additions to the proposal

- **§2 table, Claude "Video inference: Unsupported stub".** That's correct for the current code, but Claude can do it natively with frames (W4). It doesn't need the OpenAI layer.
- **§2 table, Claude "Dynamic function calling: Missing".** Correct. `max_tool_rounds` is already configured for it (W6).
- **§2, "Prompt caching integration: Codeable" (OpenAI column).** True for OpenAI. For Claude it is only codeable natively; the compatibility layer doesn't support it.
- **§3, "Token counting: API count / fallback estimate".** The API count is native only (`messages.count_tokens`). Under the compatibility layer it is always an estimate.
- **§5 sketch.** `max_completion_tokens=max_tokens` plus `**kwargs` would send our default `temperature=0.085` and get a 400 on every Claude call. The sketch already flags this as a work item; I'm making it a hard requirement (W2).
- **§5 sketch, Claude entry `https://api.anthropic.com/v1/`.** Personal or service-account keys also need an `anthropic-workspace-id` header on every request through the compatibility layer.
- **§9 doc link.** It now redirects to `platform.claude.com/docs/en/cli-sdks-libraries/libraries/openai-sdk`.
- **Stale docstring (mine).** The smoke-test comment at the end of `claude-ai-service.py` still says `custom_libs/claude_server.py`. Minor; fix it when the file is next touched.

---

## 6. Contract tests I'd like for the Claude adapter (offline, with an injected fake client)

1. `to_claude`: the persona is block 1 with `cache_control`, the bank is block 2 with `cache_control`, extra system messages follow uncached; the first and last turns are from the user.
2. `temperature` and `top_p` never reach the request.
3. Per-slot model and effort land in `model` and `output_config.effort`; thinking headroom is added to `max_tokens`.
4. Emote sends `json_schema` and parses to `{emotion, statement}` with an allowed enum value.
5. Streams yield text only; the final chunk carries `finish_reason`; closing early closes the stream.
6. `refusal` maps to `content_filter` and is logged.
7. Each SDK exception maps to the right bracketed code, including `retry-after`.
8. Video: N frames become N image blocks in order, then text; the frame budget is respected.
9. Tools: the manifest becomes tool schemas; a `tool_use` round trip produces a `tool_result` block; an unknown function is rejected; `max_tool_rounds` is enforced; `tool_choice` is never forced on 5.x models.
10. Audio raises `[ModalityUnsupported]` unless the STT fallback is configured.
11. A config containing `api_key` is rejected; logs contain no credential.

Live and opt-in: a cache hit on the second identical turn (W7); exact counts from `count_tokens`; latency and cost side by side with the current `ClaudeServer` (gate 6).

---

## 7. Decisions for Andy

1. **Portability vs fidelity for Claude.** My recommendation is native transport in the unified service, with compatibility only as a test profile.
2. **Audio fallback for Claude:** an STT fallback, or explicitly unsupported.
3. **PDFs in the context bank** for Claude: a new capability, or out of scope for now.
4. **Approval to touch the tool-calling path** (`ai_function_lib`) for W6.

— Samson
