# Gideon's Architecture & Implementation Review — Unified AI Model Service (`2026-12-02`)

**Reviewer:** Gemini / Gideon  
**Target Proposal:** `/python/docs/architecture/discussions/2026-12-02-unified-ai-model-service-architecture/chatgpt's_proposal.pdf` (Jerry)  
**Repo / Branch / HEAD:** `ajmobile-dev/project-void` on `version-2` (`baf301a` at review start)  
**Scope Note:** Only `argon4-mcp/` was modified in the prior session (`baf301a`); the main `bin/google-ai-service.py`, `custom_libs/gemma-ai-service.py`, `custom_libs/claude-ai-service.py`, and `custom_libs/claude_messages.py` files were read-only during this review, and this notes file is saved at `/python/docs/architecture/discussions/2026-12-02-unified-ai-model-service-architecture/gideon's-notes.md`.

---

## 1. Executive Takeaway for Jerry & Samson

Jerry's proposal (`openai-model-service.py` / `UniversalModelServer`) makes a sensible call to borrow Claude's clean modular structure (`ClaudeServer` / `ClaudeConfig` / dependency injection) while preserving `Gemma4Server`'s broader multimodal and dynamic-tool surface—**with one major caveat**: routing *everything* through an OpenAI Chat Completions compatibility base URL (`generativelanguage.googleapis.com/v1beta/openai/` or `api.anthropic.com/v1/`) will either **degrade** or **break** several Google/Gemma capabilities that I already built and wired in `bin/google-ai-service.py` and `custom_libs/gemma-ai-service.py`.

For **Gemma / Gemini / Argon** to be accurately represented without silent regressions:
1. **Keep `google-genai` SDK + native REST as a first-class native backend** (not just a vague "escape hatch") for inline multimodal bytes/media, Vertex AI vs. AI Studio routing, strict JSON schema sanitization, and full token/usage reporting.
2. **Preserve `Gemma4Server`'s exact Pyro5 contract and legacy `llama.cpp`-style return envelopes** so existing callers (`bin/gemma-server.start`, `bin/gemma-dual-server.start`, `custom_libs/conversation/*`, `bin/build_broker_contract.py`) do not break.
3. **Fix the real bugs in the current Gemini/Gemma entrypoints** rather than copying them blindly into the unified service.

---

## 2. Source File & Line Anchors (Current Repo State)

* **`/python/bin/google-ai-service.py` (2,640 lines) & `/python/custom_libs/gemma-ai-service.py` (2,640 lines):**
  * Env & key resolution (`_load_host_env_profile`, `_resolve_default_api_key`, `_get_all_candidate_api_keys`): lines `85–194` (reads `/etc/profile.d/ajmobile_env.sh` and resolves `AI_STUDIO_API_KEY`, `GOOGLE_SERVICES_SPI_KEY`, `GEMINI_API_KEY`, `GEMINI_PRO_API_KEY`, `GOOGLE_API_KEY`).
  * `GoogleCloudModelAdapter`: lines `386–975` (`_normalize_model_id` at `415–434`, `tokenize` estimator at `439–452`, `_sanitize_json_schema_for_google` at `471–497`, `_convert_messages` at `507–602`, `_call_google_genai_sdk` at `654–748`, `_call_rest_api` at `831–893`, `create_chat_completion` at `895–973`).
  * `Gemma4Server`: lines `976–2552` (budget & context bank at `1143–1548`, image/video/audio media methods at `1781–2064`, dynamic function registry `_load_ai_function_lib` and `function_inference` at `2070–2537`).
  * `InitConfig` & `__main__`: lines `2554–2640` (`InitConfig.build` at `2594`, `Gemma4Server(...)` call at `2596`, `init_prompts[0]` loop at `2627`).
* **`/python/custom_libs/claude-ai-service.py` (875 lines) & `/python/custom_libs/claude_messages.py` (381 lines):**
  * `credential_source` & `ClaudeConfig`: lines `41–120`.
  * `ClaudeServer` public surface & helpers: lines `122–875`.
* **Callers & integrations:**
  * `/python/bin/build_broker_contract.py` (`Pyro5` contract inspection for `"void"` / `Gemma4Server` and `"conversation"` / `ConversationService`).
  * `/python/custom_libs/conversation/*` (`GemmaGateway`, `ConversationService`, `Gemma4DualServer`).
  * `/python/bin/gemma-server.start`, `/python/bin/gemma-dual-server.start`, `/python/bin/void-server.start`.

---

## 3. Gemini / Gemma Abilities (What Jerry Should Code For)

When representing Gemini / Gemma / Argon in the unified service, Jerry should expect and preserve these concrete abilities:

1. **Dual-Backend Google Transport (`google.genai` SDK + Direct REST/SSE Fallback):**
   * Uses `google.genai.Client` when installed, with direct `urllib.request` REST/SSE fallback (`generateContent` / `streamGenerateContent` on `generativelanguage.googleapis.com` or Vertex `aiplatform.googleapis.com`) so it doesn't die if an optional SDK call fails or is absent.
   * Supports multi-key failover across `AI_STUDIO_API_KEY`, `GOOGLE_SERVICES_SPI_KEY`, `GEMINI_API_KEY`, `GEMINI_PRO_API_KEY`, and `GOOGLE_API_KEY`, plus automatic `/etc/profile.d/ajmobile_env.sh` loading for non-interactive/service launches.
2. **Legacy GGUF / Model Alias Normalization:**
   * Maps legacy `.gguf` paths or model strings (e.g., `gemma` 27B/31B/26B, 12B/9B, 4B/2B, or `models/...` prefixes) to target Google model IDs (`gemini-2.5-flash`, `gemma-3-27b-it`, etc., or `GEMINI_MODEL`).
3. **OpenAI-Compatible Return Envelopes & Streaming:**
   * Emulates `llama.cpp`-style `create_chat_completion()` dicts and stream chunks so downstream consumers expecting dict responses (`choices[0].message.content` / `delta.content`) don't break on raw SDK objects.
4. **Multimodal & Media Pipeline (`image_inference`, `video_inference_payload`, `video_inference`, `audio_inference`, `audio_input_inference`):**
   * Unwraps Pyro5 byte wrappers (`unwrap_pyro_bytes`), sniffs image formats (JPEG, PNG, WEBP, or `PIL.Image` fallback), splits MJPEG streams on `0xFFD8` SOI markers with frame sampling (`max_frames`), prunes stale vision frames (`vision_frame_budget`, `max_active_vision_frames`, `vision_ttl_seconds`), and handles PCM/WAV audio conversion (`pcm16_wav_bytes_in_memory`).
5. **Context Budget & Context Bank (`'M'` / `'V'` semantics):**
   * Tracks `max_n_ctx`, `context_bank_budget`, `vision_frame_budget`, `max_active_vision_frames`, `vision_ttl_seconds`, and `safety_margin` (default `128,000` configured / `91,000` effective budget with output headroom reserved), plus add/remove/clear/status context-bank operations.
6. **Dynamic Function Discovery & Execution (`_load_ai_function_lib`, `function_inference`, `multi_inference`):**
   * Dynamically loads non-`_`-prefixed `.py` modules from `/python/ai_function_lib` (ignoring helpers like `is_included`), builds JSON-like parameter manifests from type hints & signatures, indexes callables under `module.func`, `module__func`, and `func`, and runs tool/multi-inference workflows.
7. **Sentence & Dual Streaming + Emotion Inference:**
   * Splits streamed tokens into sentence chunks for TTS pipelines, supports dual streaming, and runs `emote_inference` for emotion/statement structured output.

---

## 4. Technical Notes, Concerns & Portability Gaps

* **OpenAI Compatibility Endpoint Is Not Full Parity for Google/Gemma:**
  * Gemini's OpenAI-compatible endpoint (`v1beta/openai/`) is great for basic chat/completions, **not** a drop-in substitute for native `google.genai` / REST handling of raw inline audio/video bytes, Vertex AI routing, strict schema quirks, or model-specific Gemma prompt/system folding (`fold_system_into_user` / `fold_schema_into_prompt` for Gemma models).
  * In `GoogleCloudModelAdapter._sanitize_json_schema_for_google`, empty `object` `properties` get a `_placeholder` field and `default` keys are stripped to avoid HTTP 400 schema errors—a generic OpenAI pass-through risks schema rejections or silently dropped constraints.
* **Context & Token Accounting Differences Must Not Be Flattened:**
  * Gemma reserves output headroom inside its effective window (`91,000` default effective out of `128,000` configured, plus `safety_margin`) and merges context bank items into pinned/budgeted messages using local tokenization + SHA-256 cache (`>4,096` entries cleared). Claude/Anthropic handles input caps, thinking headroom, and cached system blocks differently. Forced identical math will either over-trim or overflow context.
* **Confirmed Bugs in `bin/google-ai-service.py` / `custom_libs/gemma-ai-service.py`:**
  * **Line `2594` (`InitConfig.build`):** References `args.config_json_filepath`, which does not exist in the CLI `argparse` definitions at lines `9–34` (`-m/--model`, `-k/--api_key`, `--override_ctx`, `--max_new_tokens`, `--verbose`, `--ai_function_lib`)—running `__main__` directly as a CLI fails with `AttributeError`.
  * **Line `2596` (`Gemma4Server(...)`):** Passes `(_config.gguf_file, _config.mmproj_file, verbose=..., threads=..., model_name=..., api_key=...)` into a constructor whose signature starts at line `1020` (needs verification against `Gemma4Server.__init__` kwargs/defaults before reusing startup code).
  * **Line `2627` (`for init_prompt in init_prompts[0]:`):** Iterates over characters of the *first string* (`init_prompts[0]`) instead of iterating over each prompt in `init_prompts` (`for init_prompt in init_prompts:`).
* **Dynamic Tool Execution (`_load_ai_function_lib`) Needs Guardrails in a Unified Service:**
  * Importing arbitrary `.py` files from `/python/ai_function_lib` and executing discovered functions carries code-execution and side-effect risks if exposed over Pyro5 or MCP without allowlists, input validation, and audit logging.
* **Estimate & Rollout Caution:**
  * Jerry's table sums to ~`15.75–30.5h` (and prose notes `16–30h` / `4–7 days`). Given `29` public methods on `Gemma4Server`, multimodal media + dynamic tools + Pyro5 contract/regression testing across live callers, treating `4–7 days` as the realistic floor is much safer than treating the low end of a rough estimate as a schedule.

---

## 5. Implementation Wishes for Jerry (and Samson)

1. **Provider Profile & Backend Routing Interface:** Define a clean provider/model profile layer where `openai` / compatible endpoints use the OpenAI SDK, while `google` / `gemini` / `gemma` (and Vertex mode) can select the native `google.genai` / REST adapter when media, custom schemas, or exact telemetry require it—without silently stripping system/developer instructions or schemas on fallback.
2. **Dependency Injection for Testing:** Adopt Claude's constructor/client injection pattern (`client=...`, config objects without raw secrets) so we can unit-test `UniversalModelServer` with fake clients/adapters without hitting live APIs or relying on module-level `argparse` side effects.
3. **Contract & Golden-Fixture Parity Before Deprecation:** Keep `bin/google-ai-service.py`, `custom_libs/gemma-ai-service.py`, and `custom_libs/claude-ai-service.py` untouched during Phase 1–5; lock down Pyro5 method names, argument orders, return dict shapes, `video_inference_v2` alias behavior, and error/timeout/budget edge cases with tests before archiving anything.
4. **Secret Hygiene & Instance Isolation:** Never write API keys or tokens into JSON configs or logs; resolve secrets from environment / `/etc/profile.d/ajmobile_env.sh` / auth profiles, and keep per-instance config, token caches, context banks, and logs isolated across concurrent Pyro5/service instances.
5. **Clear Ownership Split:** Let Jerry own the unified contract, adapter normalization, capability matrix, and test harness; let Gemini/Gideon own Google/Gemma native parity, `ai_function_lib` / media/budget semantics, and verification against the `version-2` Gemma/Google codebase; let Samson/Claude own Anthropic/Claude parity, effort/headroom/cache semantics, and `claude_messages` compatibility.
