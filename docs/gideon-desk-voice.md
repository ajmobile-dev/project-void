# Gemini desk: spoken replies with barge-in (design and split), 2026-12-14

Andy's ask: Gideon's replies in `bin/gideon_desk` are spoken with Google's Gemini TTS, with the standard voice features: barge-in, echo cancellation, hands-free conversation. The code is split 50/50: **Stephen** owns the speech engine (Python, no Qt), **David** owns the desk integration (bridge, browser audio, barge-in, UI). This page is the contract between the two halves; change it only by agreement.

## How it works

```
agy reply chunks ──> Bridge (gideon_desk) ──feed()──> Speaker (desk_voice.py)  ── Gemini TTS, phrase by phrase
                                   ^                         │ on_audio(pcm)
                                   │ stop_speaking()          v
  mic (echoCancellation) ── VAD ── JS ── barge-in ──>  WebAudio player (app.js) ──> speakers
```

- **Audio plays in the page (WebAudio), not from Python.** Chromium's echo canceller (AEC3) uses what the page plays as its reference, so with `getUserMedia({echoCancellation: true})` the mic hears the user and not Gideon. Playing from Python (sounddevice) would hide the reference, and the echo would come back.
- **Barge-in:** while Gideon speaks, the mic stays open in hands-free mode. When sustained speech is detected (above an adaptive floor, raised during playback, for ≥ 300 ms), the player fades out within 80 ms, the TTS stream is cancelled, a reply that is still being written is cancelled, and the user's words are captured and auto-sent after the 1.5 s pause (the auto-send that already exists).
- **What was actually spoken** is known from the samples played, phrase by phrase. An interrupted reply is stored with `spoken` and `interrupted: true` in its response JSON in `gemini.db`, as in the 11-30 barge-in design (`docs/architecture/2026-11-30-barge-in.md`).

## Stephen's half: `custom_libs/desk_voice.py` (new) + `tests/test_desk_voice.py`

Build on `custom_libs/google_tts_service.py` (Gemini TTS through `AI_STUDIO_KEY`, 24 kHz mono s16le, phrase splitting). Pure Python, thread-based, no Qt, no audio device.

```python
RATE = 24_000          # mono, signed 16-bit little-endian

def speakable(markdown: str) -> str:
    """Text fit to read aloud: drop fenced and inline code, tables, images, HTML, raw URLs;
    links become their text; strip markdown symbols, list bullets and heading marks; keep sentence punctuation."""

def list_voices(region: str = "us") -> list[dict]:
    """[{"id", "name", "gender", "personality", "tone"}], cached for the process. Wraps google_tts_listings."""

class Speaker:
    def __init__(self, voice: str,
                 on_audio: Callable[[int, int, str, bytes], None],   # (utterance, phrase_index, phrase_text, pcm)
                 on_phrase_end: Callable[[int, int], None],           # (utterance, phrase_index): no more pcm for it
                 on_done: Callable[[int, str | None], None],          # (utterance, error or None): last call for it
                 synth: Callable[[str, str], Iterator[bytes]] | None = None):  # (voice, phrase) -> pcm; tests inject a fake
    def start(self) -> int            # new utterance id; cancels the current one first
    def feed(self, utterance: int, markdown_delta: str) -> None   # raw reply deltas, in order; cleaning is yours
    def finish(self, utterance: int) -> None                      # the reply is complete; flush the last phrase
    def cancel(self) -> None          # stop the current utterance: HTTP stream closed within 150 ms; on_done(u, None)
    def set_voice(self, voice: str) -> None    # takes effect at the next start()
    def close(self) -> None           # cancel and join threads; safe to call twice
```

Requirements:
1. **Fast first audio:** cut the first phrase short (at a comma, or about 12 words) so speech starts early; later phrases follow sentence boundaries. Synthesize phrase N+1 while N is still streaming (at most 2 in flight), but deliver audio strictly in order.
2. **Cleaning across deltas:** a code fence opened in one delta and closed in a later one must not be read. Code blocks may be replaced with a short spoken note ("code block omitted").
3. **Cancel:** after `cancel()` returns, no `on_audio` or `on_phrase_end` for that utterance; `on_done` exactly once. Feeds for a stale utterance id are ignored.
4. **Errors:** a failed phrase ends the utterance with `on_done(u, "message")`, never an exception in the caller's thread. Never log or print the key.
5. Callbacks run on your worker thread; the bridge marshals them to Qt.
6. **Tests (offline, fake synth):** order across prefetch, first-phrase cut, cleaning (fences split across deltas, links, tables), cancel mid-phrase (no late callbacks), stale ids, error path, `close()` twice. One optional live test, skipped unless `DESK_VOICE_LIVE=1`.

## David's half: `bin/gideon_desk`, `custom_libs/gideon_desk/{app.js,index.html,app.css}`, `custom_libs/chat_sqlite.py`

1. **Bridge:** a `Speaker` per desk. Feed `agent_message_chunk` text from the current turn; `finish` at turn end; `cancel` on a new send, Stop, chat switch or barge-in. Emit `tts_audio` (utterance, phrase, text, base64 PCM), `tts_phrase_end`, `tts_done` to the page. Slots: `set_voice_enabled`, `set_voice`, `list_voices`, `stop_speaking(utterance, spoken_text)`.
2. **Player (app.js):** a WebAudio queue at 24 kHz with gapless scheduling, an 80 ms fade on stop, and per-phrase played-sample counts → the words actually spoken.
3. **Barge-in and echo:** a hands-free mode keeps the mic open with `echoCancellation`, `noiseSuppression` and `autoGainControl`; the VAD threshold is raised during playback, with a 300 ms speech hold. Barge-in = stop audio + cancel TTS + cancel the turn if it is still running + capture → auto-send.
4. **Stored result:** `ChatDB.annotate_last_reply(chat_id, spoken=…, interrupted=True)` adds to the response JSON.
5. **UI:** a speaker toggle (voice replies on or off), a hands-free toggle, and a voice picker; settings are saved in the desk's settings file.

## Done when

- Stephen: `tests/test_desk_voice.py` all pass, `ruff` clean, a live phrase to `/tmp` WAV succeeds, and the report is in `/python/handoff/`.
- David: in the desk, a spoken reply starts within about 1.5 s of the first text, and barge-in on the Jabra stops speech within 0.3 s and sends the new question. Playing a reply with hands-free on gives no false barge-ins (echo) over 60 s.
- No commit without Andy's word. Neither half edits the other's files; questions go over the hub.

## Status 14 December 2026 (David)

Both halves are in, uncommitted: Stephen's `custom_libs/desk_voice.py`, `custom_libs/google_tts_service.py` and `tests/test_desk_voice.py` (10 offline pass, 1 live skip); David's bridge in `bin/gideon_desk`, `ChatDB.annotate_last_reply`, and the player, menu and hands-free listener in `custom_libs/gideon_desk/`.

UI: a speaker chip next to the mode chip opens a menu with Spoken replies, Hands-free and the voice list (US catalog, loaded on first open). The send button turns into Stop while Gideon speaks; Esc also stops. Settings persist in `~/.local/state/gideon-desk/agy-voice.json`.

Desk tests (CDP, fake mic from an espeak WAV, audio to a null sink):
- Three-sentence reply spoken in three phrases in order, exactly one `tts_done`.
- First feed -> first PCM: 2.05 s on the first reply of a desk session, 0.51 s and 0.54 s on later replies. The first request opens the connection; Stephen is warming it at Speaker start.
- Hands-free with a silent mic: no false capture.
- Barge-in while Gideon is audibly speaking: speech stopped 0.34 s after the interrupting voice starts (300 ms hold), the reply was stored with `interrupted: true` and `spoken: "One. Two. Three."`, and the transcribed question was sent by itself.
- Spoken-text tracking from the play clock checked with synthetic audio.

Not covered here (needs Andy at the desk with the Jabra): real echo cancellation, false barge-ins over 60 s of playback through the speakers, and the stop time on real speech. Timing logs: `GIDEON_DESK_VOICE_DEBUG=1 bin/gideon_desk` prints `[voice t] feed` and `[voice t] audio` to stderr.
