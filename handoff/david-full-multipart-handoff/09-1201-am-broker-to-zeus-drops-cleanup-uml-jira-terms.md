# 09 · 12-01 (00:00–06:00) · BROKER MOVED TO ZEUS, DROP LINES, CLEAN-UP, UML, JIRA, PROVIDER TERMS, CAMERAS FIRST LOOK
Part 09/26 · as Luther

## A. Reboot restore and repo sync
- After the Mac (00:31) and zeus (01:24) reboots, I restored the embedders, the tunnel, the Mac broker and the zeus relay. All repos synced to 2417fbb (merge of mobile's "gemini-commit" with the MCP --with-tunnel launcher, not started). The persona's zeroed sliders are the default.

## B. Broker moved to zeus (~01:55, Andy approved)
- The Mac broker got "No route to host" to zeus:5432 (macOS blocking suspected, not proved). Now transient units on zeus: void-broker (`init.gemma-4-e4b-service.json`), void-llama-tunnel (zeus 127.0.0.1:8080 → Mac llama-server), and void-embed-text/vision. The relay is stopped. First words 0.6 s; image race and recall passed.
- Rollback: stop void-broker, start void-12b, the embed tunnel and the Mac broker.

## C. Clean slate #1
- memory.* emptied (models kept) after dump `/python/.local/state/void-backups/void-memory-20261201.dump` on zeus (187 entries; restore verified).

## D. Drop lines (c95186c, pushed)
- Andy's idea: `documents/drop_lines.json` + `custom_libs/drop_lines.py`. v6 speaks a random line when any file is dropped (`_speak_line` under turn_lock, not `_say`). The summary stays in the DB, off the screen. There are 'nameless' lines (no extension) and 'unreadable' lines; `sniff()` recognises pictures/PDFs without an extension. Routine system messages go to the terminal. 58 tests.
- Andy TODO (noted): remove system logs from the chat area, e.g. "system: foxxy.pdf: no readable text...".
- Live tests: barge-in stopped a reply; "what were you saying before i cut you off?" → kept words back word for word (PASS). Wrong time 12:30 at 02:45, and "Monday" on a Tuesday (led to void_time, part 10). Seq 21 invented a camera status ("No new visual input detected...") in a real reply. Not fixed. Whisper hears "Alba" as "Halber" and "barge-in" as "margin".

## E. Order Andy set (~03:00)
1. push the file-drop work;
2. next phase: tooling and function calls;
3. then revisit settings tuned for small models.

## F. pip match (~03:20)
- mobile venv matched to zeus/Mac (boto3/botocore 1.44.13, lxml 6.2.0, soxr 1.1.0, uvicorn 0.54.0); before-list at `/python/.local/state/void-prereqs/mobile-pip-before-20261201.txt`. 404 tests pass. Andy allows full access to /python/Desktop (thinkpad.spec, intel_optimum_hardware_assessment.md). Andy wants line-by-line code teaching some day.

## G. Clean-up + UML + Jira (~03:50, while Andy slept)
- New branch `version-2` (0df9ab5). bin + custom_libs went from 531 to 142 files in 10 commits by category (backups, archived_bin, duplicates, KokoClone leftovers, superseded Gemma servers, UIs, merged into Pegasus, installers, model servers/clients, one-offs). Restore from tag `before-cleanup-20261201`; reasons in `docs/decisions/2026-12-01-cleanup.md`. 646 tests pass.
- The cleanup removed the hardware-specific server copies holding `structured_emotion_output_schema` and `bin/gemma-4-ui-client`, which loaded `configs/structured-output-w-emotion.json` (emotions angry/disgust/fear/happy/neutral/sad + statement). The schema file is still in the repo; the tag has the rest (found 12-02).
- UML: `docs/uml/build_uml.py` generates project-void.drawio plus SVGs. SVGs are rendered with PyQt6 QSvgRenderer offscreen (no rsvg/cairosvg).
- Jira: the VOID project; DEL history merged into VOID-23..54.
- Report: `/python/Desktop/Project-Void-Report-2026-12-01.pdf`; §7 lists Andy's decisions. The NVR password is still in git history: rotate.
- Conversation review (seq 16–85), not fixed:
  1. continuous speech split into 10 utterances, each cut;
  2. a dropped file (update-argon.json, an old chat) recalled as Andy's words;
  3. image notes echo the label;
  4. pocket_tts warns 62 tokens > 50.
- Andy's idea then: 3 brokers, one per big AI, joined to Gemini's conference room (Project Oversight).

## H. Provider training terms (dc867c7, migration 004)
- Andy: "only what is allowed", in SQL. `custom_libs/memory_bank/migrations/004_provider_terms.sql`: provider_terms, models.terms_id, training_check, training_pairs; tests/memory_bank/test_provider_terms.py.
- Read at the source: Anthropic, OpenAI and Google bar outputs for (competing) models; Gemma 4 Apache 2.0 allowed; xAI unread (403) = excluded. Applied on zeus at 22:55 (schema 4, 10 provider rows).

## I. Andy's SQL review (05:50)
- `/python/andys-not-so-great.sql` ("running on another server off network"): review only. Check for credentials first, mask them, don't run it, don't commit it unasked. It was read in full ~06:00.
