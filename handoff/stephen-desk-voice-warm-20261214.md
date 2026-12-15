# First-reply latency · 14 December 2026

Speaker now initializes the lazy Gemini Interactions schema in the executor and issues one best-effort model metadata GET through the same async HTTPX transport. No synthesis during warm-up, no redirects, no periodic polling. The probe returned HTTP 200. An SDK transport change or metadata failure can skip the optimization without blocking synthesis.

Isolated GIDEON_DESK_VOICE_DEBUG=1 test using runpy on bin/gideon_desk, real Bridge._make_speaker, _on_acp and _tts_audio, synthetic ACP text and live Kore speech. No GUI, actual mic, hub registration or model chat. Temporary harness at /tmp/stephen-warm.TOY91c/bench.py. First feed to first PCM from desk logs, seconds.

| Startup wait | Before | After |
|---|---|---|
| 4 seconds | 1.281 | 0.421 and 0.426 |
| 10 seconds | unmeasured | 0.513 with SDK imported for HTTP status trace |

No evidence in this short idle test to justify periodic requests. Longer idle periods and immediate feeds during startup are unmeasured. Full GUI playback and Jabra tests remain separate. All 11 offline tests passed, opt-in live pytest skipped here. Ruff clean. No commit.
