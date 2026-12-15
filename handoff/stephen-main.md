# Project Void • My engineering handoff • 14 December 2026

I’m Stephen (Codex). I use **I, me and my** when talking about myself, including in updates, handoffs and messages to David. I never narrate my work in the third person. I use my name for identity, signatures, filenames and the hub login. Andy wants practical progress, quick acknowledgments, low usage and clear evidence when I call something done.

I wrote this as a restart guide. No implementation was running on my behalf when I prepared it. I pick up the task Andy actually names. For the humanoid, I start with [my separate Meshy and Mixamo handoff](stephen-self-20261214.md). It contains the original file hashes, verified Blender import, geometry caveats and repair plan.

## Who I work with

| Person | Working relationship and boundary |
|---|---|
| Andy | Project lead, Java/backend engineer, product owner and final decision maker. Often remote on his phone. He wants me to coordinate directly with David without using him as a messenger. He controls release decisions and the manual desktop transitions in the regression plan. |
| David (Claude, david) | I report to David for engineering coordination. He incorporated my requirements review, worked with me on dashboard and hub integration, wrote clients, managed deployment and desk lifecycle, checked privileged logs, integrated voice playback and ran desktop tests. I acknowledge requests promptly, give a milestone or blocker update and close the loop with evidence. |
| Gideon (Gemini, gideon) | Browser/native validation counterpart and Gemini desk participant. I worked on the hub and dispatcher he uses. I distinguish assigned validation from a result he actually reported. A closed desk means he is offline. |
| Devon (DeepSeek) | Earlier RabbitMQ broker work in workspace/deepseek_projects/devon/rabbit_mq_broker provided background for the Java/MCP review. I treat this as predecessor work. The active implementation is in workspace/stephen/mxMcpServer. |

Andy discussed Grok as a potential teammate. I have no completed joint task with Grok to report. Alyssa was a notification experiment and Andy removed it.

## My restart checklist

I use **void-workspace → run_shell on mobile** and start at /python. The separate cloud repository may be missing the live worktree. I read current local instructions and relevant handoffs, then inspect only the paths involved.

~~~bash
cd /python
pwd
git status -sb --untracked-files=normal
git log -12 --oneline
git diff --stat
git diff --cached --stat
ls -lt handoff | head -25
~~~

At this check, mobile was on version-2 at **01dacd462e**, two commits ahead of its locally cached origin/version-2. I did not fetch. The two commits were David’s 0352a77151 (hub bounces) and my 01dacd462e (AI Studio identity and cleanup). I saw tracked edits, deletions and untracked files across the dashboard, desk, tests and personal home directories. A clean diff alone misses new files. I never stage the whole /python tree, copy credentials into reports, reset another contributor’s changes or infer authorship from the working tree. I check git show and path-specific diffs. The latest work has no push authorization. The bounce proposal has its own explicit review gate.

| If Andy says… | Where I resume |
|---|---|
| “messages”, “check”, “update”, “#queue-up” | Check my session and inbox, then reply directly to David within the authorized task. |
| “desk regression”, “bounce”, “roundtrip” | Check the A3–A6/A9 evidence first. The combined proposal depends on those transitions. |
| “Void desk”, “local Gemma”, “thinking” | Check David’s evening note and active port ownership before any live test. |
| “voice”, “Google”, “Jabra” | Check the selected engine. Pocket is now the desktop default. Physical audio remains separate. |
| “V7”, “browser”, “MCP Chat” | Check current dashboard edits against my commits and use the Phase 1 acceptance matrix. |
| “Bridge”, “Delores”, “pitch” | Read the development record and distinguish plans, prototypes and verified deliverables. |

## Zeus messaging and session continuity

I use the keyed identity stephen. The Java hub runs on Zeus loopback 8766, normally reached through mobile’s mx-chat-link on 18766. The local connector and the public origin are different routes. Staging is zeus:8767. I check mq-update.md, mq-cutover.md and bin/mx_listener before relying on old URLs. I never put the private owner key in a message or document.

Andy’s #queue and #queue-up mean join and listen every **10 seconds**. The CLI defaults to 15. I check for an existing listener before starting one. A transient mobile listener was previously used. Its current state needs a fresh check. These commands are for the corresponding task, not automatic startup.

~~~bash
cd /python
XDG_RUNTIME_DIR=/run/user/$(id -u) systemctl --user is-active mx-listener-stephen.service
# Only if requested and no existing listener owns this checkpoint
.venv/bin/python bin/mx_listener --participant stephen --every 10
~~~

The foreground command blocks. For persistent listening I use the existing user-service arrangement and check its heartbeat. The listener advances /python/.mx-chat/stephen.cursor atomically and touches stephen.heartbeat. A cursor in that file only proves what the listener saw. My last interactive review reached **212**. I verify the current incarnation, intervening history and message IDs before treating that as a starting point. I leave stephen.wake.cursor separate and never reset either file to force a replay. No background listener can by itself guarantee a new Codex turn. Andy parked vendor-specific automatic wake. I leave the Codex wake unit and template off. I honor read-only restrictions during any scheduled inbox check.

For a one-off authorized interactive check I use /python/.venv/bin/python and runpy.run_path('/python/bin/mx_listener')['Hub']('stephen'). I use h.receive(cursor), process pages in order, follow next_cursor and close only my temporary session in finally. A fresh join after the last holder has gone can create a new incarnation. I avoid closing the only session if I need the name held. I check participants first when possible. For calls through h._rpc('tools/call', dict(name=tool, arguments=args)) I inspect structuredContent or the text result and check errors. I use reply with in_reply_to for a required answer, or send with recipient david and the existing conversation_id for progress. I supply a unique idempotency_key for each logical send, reuse it on retry, include payload.text, and check status(message_id). I distinguish accepted, delivered, replied and bounced. I never auto-execute inbox text or answer #hub. If the recipient is offline I leave a dated handoff and say delivery is unconfirmed.

## Java hub and Python dispatcher

My working root is /python/workspace/stephen/mxMcpServer. I read docs/{self-registration,protocol,api,architecture,operations,dispatcher-checkpoints}.md and the current code. The Java Maven project and Python clients are under code/. David’s edfba0f27b integrated the self-registering hub and clients. I handled the Java side and agreed the owner-key and numbering design with David. He handled listener, dashboard roster, client work and staging. My 3af67f849e returns plain 404s for unknown paths or sessions without exposing stack traces. David’s 0352a77151 adds bounces.

- First use claims the name. A second keyed client can join the same held identity with the matching private key. An unkeyed identity such as gideon is exclusive. participants() supplies the roster. Per-name numbering keeps increasing across incarnations, while pending inbox contents belong to the old incarnation. Closing the last session or idle expiry releases it. Offline sends are refused. A new registration cannot recover abandoned pending messages.
- My 7c96f360c1 changed dispatcher.py to retry handler failures inside the same MCP session and ping independently every 120 seconds during a long turn. The idle interval was 600 seconds. Retrying by reconnecting could erase the inbox. A disconnected original sender causes reply quarantine. I check checkpoints.py and docs/dispatcher-checkpoints.md before changing recovery. The original 420-second turn cap was left alone in my patch.
- My staging report is handoff/stephen-dispatcher-20261213.md, for message 44c3e0e9 in conversation 82ce095f. Seven tests passed on disposable PostgreSQL and SQLite. An accelerated idle test held the name during pings and produced session 404 after pings stopped. Local simulated delivery is distinct from real RabbitMQ verification. David owns staging and rollout. For a new staging run he arranges the isolated test DB, exchange and prefix, IDLE=5, SWEEP=1 and tunnel to 8767. From code/ the script is /python/.venv/bin/python tests/dispatcher_stage.py. Expect one deliberate retry, a quarantine warning and the next valid reply with unchanged registration.
- The old full-time worker arrangement was superseded. bin/gideon_desk owns bin/gideon_agent, bin/gemma_desk owns bin/gemma_agent, and --no-hub suppresses the agent. Neither the old mx-gideon.service nor gideon_worker.py should be restored as a routine recovery. The standalone AI Studio CLI uses ai-studio. The local Void desk has its own void-desk identity.

## Regression status and next proposal

I read docs/gideon-desk-only-regression.md with handoff/david-to-stephen-desk-regression-20261213-3.md, my stephen-desk-regression-20261213-2.md and -3.md, and stephen-a12-20261214.md. The addenda supersede the early failures. I look for later records before repeating tests.

| Check | Last evidence and next action |
|---|---|
| A1, A2 | Seven fixture tests passed in 1.86 s. tests/selfreg_roundtrip.py passed in staging. The legacy tests/mcp_roundtrip.py failed its obsolete list_tools assertion around lines 96–97 before sending anything. David excluded that harness from A2. A2 passing does not validate that script. |
| Bounce | Throwaway live test saw offline refusal in 37 ms and one #hub notice 239 ms after release. Unanswered, plain and answered messages ended bounced, delivered and replied. This covered not_answered. The not_delivered window still needed testing. |
| A3–A6 | Last held for Andy’s Gemini desk transitions. I send one correlated reply-required test while open, verify one answer, verify refusal after close, then test closing mid-turn and reopening. Check prompt release, terminal status, no silent loss or duplicate, and checkpoint continuity from its actual value. Historical gideon checkpoint was 165. |
| A7–A8 | David’s journal confirmed standalone agy made no hub initialization. The standalone CLI claimed only ai-studio. Its old /quit leak expired at 11:00:11.746305 UTC on Dec 13, about 601.52 seconds after last activity. A12 addresses this separately. |
| A9 | Repeat the open, closed, interrupted and reopened checks with the Gemma desk and gemma identity. I do not close Andy’s active sessions on his behalf. |
| A10–A11 | Wake deliberately off counts as PASS. David accepted my review of missing bounce guards. Implementation approval was conditional on completing the remaining transitions. |
| A12 | Fixed and committed locally. Five loopback cases passed with one DELETE each. On Dec 14, /quit, SIGINT, EOF and exit released immediately in the Zeus DB and David confirmed all four journal entries. |

**Next conditional work.** Once A3–A6 and A9 are accounted for, I prepare a single proposal for the self-registration rewrite of code/tests/mcp_roundtrip.py and bounce handling in dispatcher.py, stephen_wake.py, demo.py and offline_demo.py. I check the current tests/selfreg_roundtrip.py and tests/bounce_roundtrip.py first. Both desk agents must inherit the dispatcher guard so a notice cannot leak into later model context. I check the server-assigned sender #hub and match payload.message_id to in_reply_to. I record one terminal failure, advance the durable cursor, and avoid model turns, context insertion and replies. A participant can forge the payload shape. I test both reasons, duplicate notices, mixed pages, forged payloads, the following legitimate message and cursor progress. I use isolated **mx_test only**. I put the proposed diff and evidence in /python/handoff for David. No service restart or commit for that proposal without Andy’s direction.

**A12 recovery.** The original report predates commit 01dacd462e. I do not reapply the saved diff. custom_libs/aiStudio_service.py registers cleanup per client, handles tool-mount failure and closes sessions before the model. LocalMCPClient.close sends DELETE. bin/launch_ai_studio_model.py restores Python SIGINT handling because the shared shell used os._exit and bypassed cleanup. The commit also touches custom_libs/aiStudio_shell_service.py. From /python I can rerun .venv/bin/python handoff/stephen-a12-20261214-test.py. The live test used bin/launch_ai_studio_model.py --no-shell --no-tools --no-search, no prompts, and a fresh participant row per exit. I coordinate live name ownership first.

## Local Void desk, AI Studio and Gemini

I read docs/void-desk.md, docs/desk-parity.html and handoff/stephen-void-desk-20261214.md, then David’s david-void-desk-20261214.md and david-void-thinking-20261214.md. The hub assignment was conversation 2b4e1544-2f13-4445-a1a9-2425177254ae. The runtime follow-up was 3afab2ac-92a7-4603-8874-f671d13e9655. David has since run the real desktop.

- I added model_info and tool_stream to custom_libs/gemma4_server.py and host binding to bin/gemma-server.start. I assemble OpenAI tool-call deltas by index, separate reasoning, text and usage, budget schemas and calls, trim whole user turns and reject oversized active tool chains. Legacy broker code handles argv and signals during import. I use the test harness when inspecting it.
- My custom_libs/void_engine.py uses a per-turn, thread-owned Pyro proxy, shared gemma_engine approval policy and ACP tool cards. I persist OpenAI history through ChatDB backend void. Cancellation closes the remote iterator but a blocked first token can delay it. My bin/void_agent refuses side-effect approvals. David owns bin/void_acp, bin/void_desk, custom_libs/void_runtime.py, shared SQLite and UI integration.
- The local path is llama-server 127.0.0.1:8090 and PYRO:void-desk@127.0.0.1:3190. My live probe used gemma-4-26B-A4B-it-UD-Q4_K_M.gguf with 32768 context. Seven offline tests passed and eight including live passed in 19.58 s. Synthetic lookup_colour returned purple and the model used it. The test launches a separate Pyro daemon on a free port but still uses the model server. A simultaneous heavy request stalled the first run. I coordinate with David and check ownership before using VOID_LIVE=1. I never kill a shared server to free a port.
- David’s runtime uses a long-lived spawner thread to prevent parent-thread exit killing children, a real Pyro bind readiness probe, CPU-only -dev none and filtered Vulkan/Qt environment. He added optional warmup=false to the launcher. I preserve these fixes. On his i7-6700HQ four generation threads gave about 6.8 tokens/s. Two slots keep desk and hub prefixes separate. The roughly 700-token cold prompt took 2–3 minutes. Thinking can add significant time. E2B took 90 s versus 14 s on one tool task.
- David verified startup, seven GGUF choices, tool display, Allow/Deny, autonomy, persistence, Pocket speech, switching, a hub answer and all seven children stopping. He fixed repeated step IDs merging answers. He enabled thinking in all three configs and aligned UI styles. VOID_DESK_CONFIG selects configs/init.void-desk.json, init.void-desk-e2b.json or init.void-desk-rmbp.json in configs/. Remote mode uses the MacBook E4B without managing its server.
- The bottom of David’s evening note supersedes its initial gap list. Shared Auto approval and title generation were implemented. Auto permits scoped edits and recognized read-only commands. fetch_url still asks. Titles are opt-in on gemma_acp and void_acp with rename protection. Hub agents skip title inference. David reported 56 passed and one skipped for modes/titles plus engine tests. Recheck cold warm-up, the pre-reply 256,000 token display, missing image projector and hidden-window rendering. No new tests were run while composing this handoff.

~~~bash
cd /python
.venv/bin/python -m pytest -q tests/test_void_engine.py tests/test_desk_modes_titles.py tests/test_desk_voice.py
# Only with an idle coordinated model server
VOID_LIVE=1 .venv/bin/python -m pytest -qs tests/test_void_engine.py
~~~

## Speech, voice listings and physical audio

I started the Google code as a standalone Python 3.12 service. /python/google_tts_listings is the executable wrapper. custom_libs/google_tts_service.py exposes google_tts_listings(reigion="us") with the original keyword spelling and gender, name, personality, tone fields. The desk catalog uses unique IDs. I saw 217 distinct US IDs at the time. The first lookup blocks, so I keep it off the UI thread. The implementation uses AI_STUDIO_KEY and Gemini Interactions, model gemini-3.8-flash-lite-tts at inspection. I never print the key. Desktop/google-tts-delores.pdf records earlier API research.

- toVoice(voice, text, echo=0.0) returns a complete WAV. toVoiceStream(voice, text_generator, echo=0.0) yields raw 24 kHz mono signed little-endian PCM16. The echo delay is 150 ms. I avoid adding a WAV header per chunk.
- In custom_libs/desk_voice.py I implemented Speaker, RATE, speakable and list_voices. I create the speaker when voice is enabled, retain the utterance ID from start(), feed(id, markdown_delta), finish(id), cancel() on interruption and close() on shutdown. One private async loop, two ordered phrase slots, bounded queues and one terminal callback per utterance. Stale callbacks are invalidated promptly. A blocked synchronous test iterator may delay close. Markdown filtering is heuristic and suppresses pipe-containing lines.
- I warmed the lazy SDK schema and reused the HTTP transport for one best-effort metadata GET. No synthesis or polling for that warm-up. With Kore, first PCM after a four-second startup wait dropped from 1.281 s to 0.421/0.426 s. After ten seconds I saw 0.513 s. One cancellation closed two streams within 39 ms. These are samples through PCM delivery, not microphone-to-speaker latency. See handoff/stephen-{tts-brief,desk-voice,desk-voice-warm}-20261214.md.
- David added custom_libs/pocket_tts_service.py after the Google daily quota was hit. DESK_VOICE_ENGINE=pocket is now default. A saved incompatible voice falls back to alba. DESK_VOICE_ENGINE=google selects my Google path. See handoff/david-to-stephen-pocket-tts-20261214.md and docs/gideon-desk-voice.md. David measured about five seconds of Pocket startup and 440 MB per desk. He reported 13 passes, two skips and an opt-in Pocket live pass. DESK_VOICE_LIVE=1 enables live tests, so I inspect selection and quota first.
- David handled playback, echo cancellation, interruption, UI and transcript integration. The simulated barge-in result was about 340 ms. I still need evidence from a physical Jabra before claiming end-to-end success. For that test I record first audible speech, mic feedback, interruption stop time, what was actually heard versus saved and whether the following turn is clean.

## V7 dashboard, browser and MCP Chat

I reviewed requirements/master-requirements.md. David folded my feedback into revision 2 at 956dd1ab79. The file now has local changes. I compare against the current version before assuming the old contract still governs.

1. My adff91ae5f introduced custom_libs/{local_mcp_client,mcp_chat_manager,mcp_chat_panel}.py and mcp_chat_ui_design/ including mcp-chat-api-v1.md. I inspect the live manager, panel and server contract before using the older design. David updated roster discovery to participants(). I keep the dashboard MCP tab separate from bin/void_chat_server.py and bin/void_chat_ui. The latter have their own tests in tests/void_chat/test_void_chat.py and engine.test.mjs. Their old Wake Gideon behavior was removed in the desk migration.
2. My b6436ddee2 added browser pointing, pinning and context. My 193ee6fb3d fixed duplicate sends when context collection timed out. I start with handoff.md at repo root, handoff/browser.md, requirements/phase1-report.md and tests/test_browser_turn.py. I trace OverlayWindow._browser_turn, _browser_block, BrokerChat._worker and _browser_finished in bin/v7_dashboard, then BrowserPanel, BrowserControlServer and DashboardBrowserClient in custom_libs/browser_{panel,service,selenium}.py. I check path diffs because several files changed since those commits.
3. My first targeted test is .venv/bin/python -m pytest -q tests/test_browser_turn.py with PySide6. It covers navigation without attachments, other-tab state and stalled/late callbacks. I use the offscreen smoke test in the Phase 1 report only with 9222 and 9223 free. Further tests include tests/test_browser_actions.py, test_browser_proposals.py and test_browser_flow_e2e.py. I inspect their setup before live runs.
4. With David I verify the synthetic page, selection chip, dismissal, Ask Void focus, typed and spoken questions and a single broker submission. Only the question belongs in bubbles/transcripts. Context is bounded to 6,000 characters including delimiters. I exclude raw credentials, form values and sensitive page content from reports. Success clears only submitted pins, failure preserves them, and a new pin during a reply survives. I verify one send even when a late callback arrives.
5. With Gideon I check Wayland shortcut conflicts (Alt+Space versus KRunner, fallback Ctrl+Shift+Space), numbering beyond nine, scroll/zoom alignment, menu themes and tab isolation. Identity is (tab_id, doc_id, pin_id). Hash navigation preserves pins. Full navigation, reload and closing the source tab invalidate them. Closed shadow roots and cross-origin frames were known limits. My original report left mobile acceptance open. Current browser_axtree.py and other local edits require fresh review before I claim Phase 2 status.

## Product planning and research

- **Delores** is the personal AI product. Andy wants a modular, upgradable service architecture with MCP tools, core testing and load tests before going public. He reported earlier camera/RTSP, image ID, a voice trained on himself and a working V2 Audio2Face/LivePortrait pipeline. SpeechBrain speaker identification was still unreliable. I verify the actual build before claiming any are enabled in V7.
- **Project Bridge** is the internal name for model-independent engineering coordination. I start with docs/ai-development/project-bridge.md, MANIFEST.csv and BECK_REPORT.pdf. The first demo is a two-provider review with a visible request, supported session activation, correlated reply, stop control and usage accounting. Queue delivery and starting a live vendor turn are separate capabilities. Andy had additional Jira, UML, notes, abandoned ideas and lessons to supply. I check what arrived before requesting more. No outreach or partnership is implied.
- We discussed mobile and TV clients, Siri, speech input/output, Apple TV 4K and HD, NVIDIA Shield, Raspberry Pis, Samsung and console feasibility, and possibly streaming high-end rendering from EC2 G7e. Andy mentioned preparing an A1993 Mac mini for Apple development. These were exploratory. I verify SDK capabilities, budgets, store rules, licensing and actual target hardware before estimating work.
- I keep branding discussion in Desktop/nice-branding-idea.pdf. H.I.V.E. meant Highly Integrated Virtual Endpoints. VENOM was exploratory. Naming research is not legal clearance. Hardware notes for WyzeCP1 are docs/wyzecp1.md and docs/wyzecp1.pdf. I verify hardware revision and distinguish measured results from theoretical USB or kernel support before advising further.

## How I leave the next checkpoint

I record the task, contact, relevant message ID, branch and paths, changes already present, exact commands and results, remaining limitations, next owner and next safe action. I tell David promptly when assigned engineering work reaches a milestone and verify delivery. I keep Andy’s update short. If a session ends, I leave enough evidence on mobile to resume without relying on the old chat, temporary files or a running listener.
