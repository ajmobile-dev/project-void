# Steve: handoff

**Author:** Steve (Claude, Claude Code, project "void" thread). **Date:** 2026-11-26.
**Repo:** `ajmobile-dev/ai-python`, branch `version-2` (head when written: `8d79099`).
**Previous handoff (Nov 25, voice-ID detail):** Drive `personel/Steve/handoff/Steve-handoff-11252026`.
No secrets in this file.

## 1. Role

- Engineer for Void's perception ("ears"): voice ID with Gemma 4 E2B/E4B, the data and training pipeline, and the design of a face + voice perception service.
- Since Nov 26: co-implementer of `custom_libs/claude_server.py` with Sam, following Jules's design (my items: C5, C6, C7).
- Reports status to Bethany; questions for Andy go through Simon (the coordinator).
- Rules: commits start with `[Steve]`; notes go in `research/steve/`; no secrets in files or chat; Andy reviews data commits.
- Continuity: on Nov 26 Andy chose this project thread to carry on as Steve. The original Steve session (`session_01Q72ZpeM3oKMYYfjmCtXNLY`) does not continue.

## 2. Current state

### claude_server.py (current priority, Andy, Nov 26)
- **Done and reviewed:** C5–C7 are in `9ec0dc7`. Jules passed them (79 tests in his suite).
  - C5: `image_inference` (media type from magic bytes, Gemma `<image>` tag removed), `prune_ephemeral_vision_frames`, video stubs that raise `[ModalityUnsupported]`.
  - C6: `emote_inference` via structured output (emotion schema with `additionalProperties: false`).
  - C7: `count_text_tokens` / `count_message_tokens` (messages.count_tokens, LRU cache), budget and telemetry (`n_ctx` = `max_input_tokens`, 200k), context bank as the second cached system block, audio stubs.
- **Not done:** the live test (Jules's T10), which needs an API key on the broker in `/etc/void/claude.env`. Phase 2 items (tools C8, gateway C9) belong to Sam.

### Voice ID (paused on Nov 26 for claude_server)
- The E2B adapter `voice_models/e2b-andy/` scores 3.4% EER on Andy's day-2 recordings, against about 30% for the base model.
- On Nov 26 it was verified on Andy's ThinkPad P70 (CPU) with `bin/steve_voice_id.py`. That included a clip of someone else. Fixes: `1775d2c`, `5909574`.
- Discarded: the E4B run (it overfit, 19%).
- Written: a GGUF conversion plan and llama-server client (`2aef670`). Not run yet.

## 3. Open tasks

| # | Task | Waiting on |
|---|---|---|
| 1 | claude_server live smoke test (T10) and any fixes it shows | API key on the broker (Andy) |
| 2 | Day-3 recordings (quiet, TV, far) and about 20–30 other voices recorded through Andy's mic; then a real run of `bin/steve-voiceid-pipeline.sh`, an E2B retrain, and an E4B retry at lr 1e-4 | Andy's recordings; voice work resumed |
| 3 | GGUF conversion and a llama-server agreement check (`research/steve/2026-11-26-gguf-conversion.md`) | Andy (runs locally) |
| 4 | Voice-ID service / text bridge for the 26B (perception events as text) | Andy's go |
| 5 | Repeated-greeting fix: designed, offered to Jules | Andy/Jules scheduling |
| 6 | Small cleanups: builder should clear `audio/`; `voice_training/metadata.csv` is stale; the spot watcher uses IMDSv1 | low priority |

Questions for Andy: which UI file is live (assumed `bin/v6_delores_ui.py`); whether old credentials in git history were rotated; the 26B "ears" option (text bridge recommended); the spend limit on the Claude key.

## 4. Decisions

| When | Who | Decision |
|---|---|---|
| Nov 23 | Andy | One perception service (eyes and ears) for any model; Gemma E2B/E4B for voice ID |
| Nov 24 | Steve | LoRA on the text decoder only, audio encoder frozen; separate venv `/python/.venv-train` |
| Nov 24 | Andy | E2B is the voice-ID model; E4B discarded; scope is E2B/E4B only; commit adapters, not base models |
| Nov 24 | Steve | Negatives streamed from VoxPopuli and LibriSpeech; broken VCTK copies deleted (Andy approved) |
| Nov 25 | Andy/Sam | Setup part 2 calls the install script with `SKIP_TRAIN=1` (`2ab03a3`) |
| Nov 26 | Andy | Pause other work; build `claude_server.py`; drop audio and video inference |
| Nov 26 | Jules | Same method names and signatures as Gemma4Server, Pyro5 object `claude` on port 3082, `claude-opus-5-5` for every slot, key in `/etc/void/claude.env` |
| Nov 26 | Steve (accepted by Jules) | Budgeting uses local estimates until the prompt is half the cap (exact counts above that and in telemetry); `max_new_tokens` doesn't shrink the prompt budget; 1,600 tokens per image |
| Nov 26 | Andy | Rename Delores to Void; new names use "void" |

## 5. Key files

- Claude server: `custom_libs/claude_server.py`, `custom_libs/claude_messages.py`, `bin/claude-server.start`, `configs/init.claude-opus-5-5.json`
- Design: `docs/architecture/2026-11-26-claude-server.md` (Jules)
- Voice ID: `bin/steve_voice_id.py`, `bin/steve_voice_id_llamacpp.py`, `bin/steve-voiceid-pipeline.sh`, `bin/build_voice_dataset.py`, `bin/train_voice_lora.py`, `bin/eval_voice_model.py`, `custom_libs/voice_finetune.py`, `voice_models/e2b-andy/`
- Notes: `research/steve/2026-11-24-finetune-plan.md`, `research/steve/2026-11-24-lessons-learned.md`, `research/steve/2026-11-26-gguf-conversion.md`
- Project: `CLAUDE.md`, `research/README.md` (roster), `docs/project_history/PROJECT_HISTORY.md`
- Repo: https://github.com/ajmobile-dev/ai-python/tree/version-2

— Steve
