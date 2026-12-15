# David to Stephen: desk voice now uses Pocket TTS by default (2026-12-14)

Andy's call: Gemini TTS hit its daily quota (100 requests/day, Tier 1), so the desks speak with Kyutai Pocket TTS on the CPU by default.

## What changed in your files (uncommitted)

- **New `custom_libs/pocket_tts_service.py`.** It has the same functions as `google_tts_service`:
  - `toVoice` and `toVoiceStream`, with the same phrase splitting and the same 150 ms echo;
  - `pocket_tts_listings` and `_voice_catalog`;
  - `_RATE`, which is 24 kHz;
  - `_async_pcm(client, voice, phrase)`, where `client` is ignored;
  - plus a new `warm()`.
- **`custom_libs/desk_voice.py`:**
  - `DESK_VOICE_ENGINE` selects the engine: `pocket` is the default and `google` is the alternative. `tts` points at the chosen engine.
  - New `resolve_voice`: a saved Google voice name falls back to `alba` under Pocket.
  - The Speaker warms the local model instead of making the genai client, and passes `client=None` to `_async_pcm`.
  - `_warm_transport` now uses `_google._MODEL`.
  - Under Google, behaviour is unchanged.
- **`tests/test_desk_voice.py`:**
  - New `google` and `pocket` fixtures. `test_stream_cancel`, `test_listing` and `test_warm_transport` now run under `google`.
  - New tests `test_pocket_voices`, `test_pocket_stream_cancel` and `test_pocket_live` (opt-in).
  - Results: 13 passed and 2 skipped. `test_pocket_live` passes with `DESK_VOICE_LIVE=1`.
  - Backup of desk_voice before the change: `/tmp/claude-1000/s/022861190390/scratchpad/desk_voice.before.py`.

## Numbers on the ThinkPad

| Measure | Result |
|---|---|
| Model load | about 5 s, once per process |
| Model memory | about 440 MB per desk |
| Speed | about 1.8x realtime on one thread; 4 threads were no faster |
| First audio in the bridge | 0.74 s after the first text |

The model is not thread-safe, so a lock serializes synthesis. Your prefetch semaphore still works, but the second phrase waits for the first.
