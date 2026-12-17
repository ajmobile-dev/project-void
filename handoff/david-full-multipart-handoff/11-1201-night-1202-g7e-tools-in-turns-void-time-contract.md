# 11 · 12-01 night → 12-02 · g7e EC2, TOOLS IN TURNS, void_time, SPLITTER/AUDIO FIXES, broker_contract.xml, ROLLBACK TO MAC, 12-02 TALKS
Part 11/26 · as Luther

## A. g7e (Andy's fresh instance from his AMI, ~21:45)
- Host "void", Fedora 45, 32 vCPU, 249 GB, RTX PRO 6000 Blackwell 96 GB; 150 GB xfs /python (UUID, nofail); 1.7 TB nvme2n1 instance store unformatted. Andy fixed /aws/keys perms (python-owned); ssh.ec2 uses $EC2_SSH_KEY. Models: E2B, E4B, 12B, 26B-A4B, 31B.
- 26B-A4B first (transient void-llama-26b): -c 262144 -np 2, 21.7/96 GB VRAM, first load ~3 min (lazy EBS). Probe: 10/10 tools, 197 tok/s, vision OK.
- **"Let big hosts breathe"** (7f77618): MAX_N_CTX_SIZE 128_000 → 1_048_576; the fixed 91_000 budget and 40_000 bank caps were removed (server n_ctx rules); v6 `-mxt` default 150 → 0 (broker default); PDF cut 30_000 → 1_000_000 chars. New `configs/init.gemma-4-26b-a4b-g7e.json` (conversation: max_new_tokens 1024, turn_timeout_s 300, camera_entries 8, media_history_frames 2, max_video_frames 16, image_wait_s 10, recall_k 8, min_score 0.3). zeus e4b config got max_new_tokens 150 (backup .bak-20261201).
- **Void live on g7e (~22:15):** zeus void-llama-tunnel runs AS ROOT (zeus has /aws/keys/ohio.pem root-only): `ssh -N -i /aws/keys/ohio.pem -o StrictHostKeyChecking=accept-new -L 127.0.0.1:8080:127.0.0.1:8080 fedora@ec2instance`; the broker was restarted on the g7e config. First sentence 0.65–0.79 s.
- Assessment (Andy asked): ConversationClient/v6 had NO tool path; ai_function_lib had only 4 tools (local_news, top_stories [broken: undefined `topics`], get_the_time, get_weather [key missing from broker env]); routing is a JSON router prompt with no native tools param; thinking was forced off globally; no audio route for non-audio models (26B has no audio encoder); ASR (whisper tiny.en) and TTS were client-side; scanned PDFs refused.

## B. Tools inside spoken turns (3b376f1, Andy: "Wire tools into turns")
- `SessionConfig.tools_in_turns` ("off" default | "auto"), `tool_result_chars` 4000, per-call options["tools"]. In speak(): after input recorded + turn_started, `_tool_step` routes once via `gateway.route_tool` = `function_inference(..., synthesize_response=False)` (frozen code only CALLED). TOOL_CALL/TOOL_RESULT go on the timeline (shared `_record_tool`), reply.context_upto_seq moves past them, then the normal streamed reply. Router failure → reply without a tool (meta tool_step.error). Files: conversation/gateway.py, model.py, session.py, tests/conversation/test_tools_in_turns.py (8).
- Live: get_the_time routed 1.0 s; local_news 5.3 s (scrapes all); no tool 0.7 s.

## C. void_time (custom_libs/void_time.py + void_time.sql)
- Bug found: `timing_utils.get_llm_readable_timestamp_cleaned()` returned UTC (used by the time tool AND the v6 persona current_time); the EC2 TZ is UTC.
- void_time: zone = given > VOID_TIMEZONE > host (/etc/localtime, /etc/timezone, TZ) > UTC; clock = SNTP (time.google.com, time.cloudflare.com, time.nist.gov, pool.ntp.org) > HTTPS Date header > system; offset cached 15 min online / 1 min offline; `now()`, `now_for_llm()` → 'Tuesday, December 1, 2026, 10:26 PM EST', `status()`. `VOID_TIME_SERVERS=off` (tests set it). Clock.get(wait=False) refreshes in the background.
- Wired in: timing_utils → void_time (UTC fallback); assembler clock()/stamp() in the session zone (new SessionConfig.timezone; a contextvar per assemble).
- DB: `void.user_now(zone text default null, refresh boolean default false)` → time_text, at, local_time, zone_name, zone_source, clock, online, offset_s, checked_at, errors; `void.now_for_llm(zone)`. Zone order adds Postgres TimeZone (skipped when UTC/GMT). Cached per connection in SD: 0.6 ms cached, 15 ms refresh. APPLIED on zeus.

## D. 12B on the g7e + zeus on version-2 (b21a4cd)
- EC2 void-llama-g7e = 12B + mmproj, -c 262144 -np 2 -b 4096 -ub 2048; 14.6 GB VRAM; vision, video AND audio. First sentence 0.86–0.94 s.
- zeus switched to version-2 with a **sparse checkout** excluding `/db_data_loads/` (owned by user zeus; undo: `git sparse-checkout disable`). DB backup before migration: `void-before-v2-20261201-2251.dump` (12.7 MB, 93 entries). Migration 004 applied (schema 4). Live: "what time is it" → get_the_time → correct EST time.

## E. Two bug fixes (9d271c5)
- Splitter: `_NEVER_ENDS` titles (Dr., Mr. …) never end a sentence; other abbreviations (Inc., St., Co., months) end one when the next word is a capitalised usual sentence start; it waits while the next word is arriving.
- audio_inference on 12B: put the developer guide line + question BEFORE the audio (audio-first 0/3 → text-first 3/3).
- Found by a test race: a document summary was dropped while a picture was being described. `_perceive(wait_s)`: document summaries now wait (turn_timeout_s); camera frames still drop. Tests: tests/dual/test_splitter_and_audio.py (12), tests/conversation/test_perception_lane.py (2). 343 pass. Harness 39/42 (left: emote persona snark, plus 2 tests sized for E4B).

## F. Jira + UML (53b540a)
- VOID-56..67 under epics VOID-25 (tooling), VOID-23, VOID-4, VOID-24. DONE: 56 tools in turns, 57 void_time, 58 splitter, 59 audio, 60 doc race, 61 g7e/zeus v2, 64 home cameras. TODO: 62 permissions (waiting on Gemini), 63 tool library (biggest gap), 65 harness sizing, 66 thinking mode, 67 scanned PDFs. Also VOID-9 (contract doc update), VOID-47 (manual restarts), VOID-55 (camera OS, Jan), VOID-46 (image refused during a clip). UML has 14 diagrams (incl. 14-class-time-cameras).

## G. Clean slate #2 (23:40): no plan carries over; the memory DB was NOT cleared.

## H. 12-02
- **broker_contract.xml** (2363d26): Andy first asked for broker_contract.py, then said "go universal. xml". Repo root, generated by `bin/build_broker_contract.py` from Pyro5-exposed methods of ConversationService ("conversation", 19) and Gemma4Server ("void", 30): params (type, wire type, required, default), returns, streams, summaries with sources, transport notes, enums, TimelineEntry, SessionConfig, TurnEvent variants, error codes. Rerun after changing either class.
- Andy stopped the EC2 → **rolled back to the Mac** (python@r-mbp tunnel; broker on init.gemma-4-e4b-service.json; tools_in_turns off; zone New York).
- Usage lesson (part 02): 647 calls, 817K context; one task per session.
- 12-02 talks (session 3611de5e, no code):
  - Andy is checking router exposure ("rushing cautiously"). I listed the cloudflared tunnel, open Postgres and open EC2 3180.
  - I reviewed a ~900-line third-party MCP "bash_exec" server: it describes safety it doesn't have ("strict_allowlist" never used, `/api/exec` skips even the five-pattern check, MCP protocol bugs, orphaned processes, DNS rebinding). Gemini Neon reviewed it independently and agreed. Keep reviews independent.
  - Andy joked that Gemini denied being Gideon by citing The Flash ("BBRING HIM BAACK!!!").
  - Expressive TTS vs streaming: emotion was traded for latency; the emotion schema was found (see part 09 G).
  - Holo display: Gemini's 2×2×2 beam-splitter (render showed 4×4×4). My take: 1×1×2 (2 OLEDs, no seams through the face); a Pi Zero 2 W or Pi 5 can drive it; every output is just another broker client (old Nexus 7, v6, a holocube).
  - Memory-as-written-notes insight: banks work this way.
  - Claude API in his own client: Console API key, per-token billing, prompt caching; trait sliders are not a policy problem.
- Andy's 12-03 plan (never started, parked): go over backend tooling together; a **lockdown script** (develop open, then one script takes access away); branch `version-claude-1` (Claude API behind the broker, sanitized/locked, Console key not the subscription, per-response cost tracking + spend limit, prompt caching from day one).
