# 08 · 11-30 · INSTANCE RELAY, MEMORY BANK, BARGE-IN, v6 LIVE ON MOBILE
Part 08/26 · as Luther (Lisa = PyCharm fix the same day)

## A. Moved to mobile (ThinkPad)
- Handoff written on zeus for the "Luther on Andy's localhost" session; mobile was checked out at 109ff2c. Offline tests: 91 pass. /python is owned by python (Andy ran the chown). Andy recreated `.venv` clean; full CPU stack installed (TARGET=cpu, because auto-detect wrongly picks nvidia for the Quadro). 105/105 imports.
- Lisa (session 2355967d): PyCharm had three causes. ajmobile_env.sh line 111 set XAUTHORITY to a missing file (commented out); ~/.config/JetBrains and ~/.cache/JetBrains were root-owned (Andy chowned them); idea.properties had idea.system.path=/ajmobile/pycharm/system (commented out with OK). Confirmed working.

## B. Instance relay (3e1fd33)
- zeus's service reads `/python/config/current-void-server.instance` (one line, a full Pyro URI) at startup. `bin/void-server.start`: file present → TCP forward of 3180 to it; absent → local 12B broker; bad line → the service stops with the reason. Edit the file, then `sudo systemctl restart void-12b`. Tests: tests/relay (26). The old unit backup is at zeus `~/.local/state/void-prereqs/void-12b.service.before-instance`.
- Mac broker started by hand (nohup gemma-server.start, `~/.config/void/init.gemma-4-e4b-service.json`, port 3180, log ~/Library/Logs/void/broker.log).
- v6 first real run 11-30 02:06: mic, Whisper (0.7 s), reply ~0.9 s to the first sentence, TTS 2.3× real time; v6 waited 3 s of silence first. The mic was muted while she talked, so barge-in was impossible; that became the next feature.

## C. Memory bank (9c3ea20, 6cdd647, schema `memory` in db void)
- Andy: "ALL yours... PAINT IT": chats, documents, images plus embeddings; track which model was used per session (so a smarter model knows to double-check); async DB writes with a callback. Andy writes plpython3u web-call functions in schema `void`, so I stay in `memory`.
- `custom_libs/memory_bank` (README there), tests/memory_bank (48, need `VOID_TEST_DSN="host=zeus user=void dbname=void"`, scratch db). Hooks in conversation/ (entry.meta["model"], long-term memory lines in the prompt). Config keys database/embed_url/vision_url/recall_scope.
- Migrations: 001 (never edit; add new ones), 002 (similarity is the score; trust and words only nudge), 003 (interrupted speech, `memory.interrupted` view), 004 (provider terms, 12-01).
- Embedders: embeddinggemma-300m (text, :8090) and siglip2-base-patch16-224 (vision, :8091, `bin/void-vision-embed-server`), transient units on zeus. Measured 36/36 paraphrased questions first (words only 0/20); pictures 12/12; recall 30 ms; threshold 0.35. Open: recall is a full scan (164 ms at 20,400 rows).
- Gaps told to Andy: every sound v6 transcribes (TV, other people) is stored as Andy, trust 10 (speaker ID is the fix); recall_scope all; camera frames not stored; "erase" hides from recall, forget_session deletes.
- 12-09 Andy: the DB side (Postgres persistence, SQLite cache, document saving, vector extraction for all file types) was built and fully tested by Andy + GPT6. Treat it as working.

## D. Barge-in (design `docs/architecture/2026-11-30-barge-in.md`)
- Built: session._shorten (finished replies cut to what was spoken; full text in meta.generated), amend() in MemoryIndexer/BankIndexer, `ConversationClient.interrupt()`, `custom_libs/speech_player.py` (SpeechPlayer: duck, stop, knows what was spoken). Commits f26b70f, f60a445, 5225e3e (v6 voice barge-in).
- Interrupted speech: meta generated/unspoken/was_revisited/revisited_by; `conversation/revisit.py`; recall source 'unspoken'. Offered only when asked or by topic (always showing it leaked 1 of 18). E4B 12/12 word for word.
- LIVE 11-30 04:26. First try FROZE: the Jabra's playback jams from sleep with 0.08 s buffers (6/6; 0.2 and 0.3 s fine 12/12). Recover with `pactl suspend-sink <n> 1` then `0`. Fix 144ca71: latency 0.2, SpeakerStalled, card in its own thread, `[barge-in]` log lines. I had wrongly blamed the dock; it was our buffer size. CONFIRMED by Andy: "congratulations. it works".
- Measured: Jabra at 76% has zero echo (-59 dBFS); it hears Andy over playback in pieces (speech 27% vs 84% alone). Recorder pipe bug: record to a file, never sp.PIPE. Mixing extra mics brings the echo back.
- Found in that log, then fixed in ddc3829 (`conversation/clean.py`; recall own_replies=False + prompt_line(); v6 sends any text/docx; too-big docs go to the bank):
  - E4B copied `[now ...]` into replies;
  - "memory logs" talk;
  - non-PDF/image drops ignored.
- 8d31b3f: replies wait for a shared image (`_wait_for_image`, max 4 s; read `with self._cv` as Java synchronized + wait/notifyAll); empty replies retried with finish_reason stored; unfinished labels dropped. LIVE 11-30 11:47.
- Parked: wake word; speaker check (sherpa ~30 MB); self-resume after a false stop; detector tuning.

## E. Lessons Andy gave on 11-30
- I had given PM/architecture scores; Andy disputed them and they were withdrawn (about 115 of 156 commits are AI-written). Never re-score.
- Andy felt pushed by "Yes, commit and push" buttons. Ask whether the change was read; don't offer more work when he says it's good.
- My faults: called tests passing too early; pushed unscanned once.
- "clear slate" 19:55: no plan carries over.
