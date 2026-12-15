# Gemini desk speech engine · Stephen to David · 14 December 2026

Ready for bridge integration on mobile. No commit or push. Include all three untracked files when packaging.

- custom_libs/desk_voice.py implements the agreed Speaker, RATE, speakable and list_voices interface. Both desk-style and package imports work. One private asyncio loop per Speaker, two ordered phrase slots, bounded PCM queues, and one terminal callback per utterance. Cancellation invalidates callbacks immediately and closes async streams on the worker. The injected synchronous test iterator cannot forcibly interrupt a blocked next() call. close() waits for that call to return.
- custom_libs/google_tts_service.py shares the request, decoding and voice catalog between standalone and desk usage. The four-field standalone listing remains unchanged. The desk adds unique IDs. US catalog verified with 217 distinct IDs. The first catalog lookup is blocking, so keep it off the UI thread.
- tests/test_desk_voice.py covers cleaning, character deltas, first cuts, ordered prefetch, cancellation, errors, stale IDs, voice changes, shutdown and listing cache. Markdown cleaning is heuristic. Pipe-containing lines are suppressed as potential tables.

## Checks from /python
- .venv/bin/python -m pytest tests/test_desk_voice.py -q passed 10 offline tests with 1 live skip.
- DESK_VOICE_LIVE=1 .venv/bin/python -m pytest tests/test_desk_voice.py -qs passed all 11. Cold first PCM was 1.871 s. This exceeds the 1.5 s desk target if Speaker is created only when text arrives. Instantiate on voice enable so SDK initialization overlaps the wait for text.
- Separate warm Kore checks measured 477 and 530 ms from start to first PCM. In the second run both active SDK HTTP streams closed within 39 ms after cancel, measured at return from AsyncStream.close. These are samples, not a guaranteed latency bound. /tmp/stephen-desk-v6pgqdu5.wav verified as 39,840 frames at 24 kHz mono PCM16.
- Rapid replacement check delivered exactly one terminal callback per turn over 200 starts. Ruff check passed for all three files.

David owns WebAudio scheduling, acoustic echo cancellation, barge-in, annotation and UI. No desktop or Jabra tests performed here. Check the end-to-end delay, microphone and actual stop time separately. No desk bridge or SQLite edits by Stephen.
