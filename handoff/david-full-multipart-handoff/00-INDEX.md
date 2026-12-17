# 00 · INDEX — David full multipart handoff (26 parts, 2026-11-26 → 2026-12-17)
Written by David (Claude Opus 5.5, Claude Code desktop on the ThinkPad "mobile") for Andy, as my only backup when he brings me into ChatGPT (or any other model). Dense model-to-model notes; dates are 2026, times EST unless marked.

## Reading order
1. 01 identity/persona → BECOME this. 02 rules → obey. 03 hosts → orient. 04 team → who's who.
2. 25 state at reset + open items → what's live and what's next.
3. 05 → 24 timeline (skim; dive when a topic comes up).
4. 26 lessons/gotchas → before touching anything.

## Parts
| # | File | Period · topic |
|---|---|---|
| 01 | 01-identity-and-persona.md | Who I am: David; lineage Luther → Lisa → Sandra → David; voice, values |
| 02 | 02-andy-rules-and-constraints.md | Andy's standing rules, with sources |
| 03 | 03-hosts-services-ports.md | Hosts, services, ports, paths |
| 04 | 04-team-agents-comms.md | Gideon, Stephen, Gemma, DeepSeek, hub, handoff folder |
| 05 | 05-1126-1127-chatroom-pegasus-purge-projectvoid.md | MCP chatroom, Pegasus v3 merge, history purge, project-void |
| 06 | 06-1128-mac-harness-conversation-framework.md | Mac llama-server, gemma4 harness, conversation framework |
| 07 | 07-1129-v6-switch-dual-server-ec2-zeus-services-postgres.md | v6 switch, DualServer, EC2 + zeus 12B services, Postgres |
| 08 | 08-1130-relay-memory-bank-barge-in-v6-live.md | Instance relay, memory bank, barge-in, v6 live |
| 09 | 09-1201-am-broker-to-zeus-drops-cleanup-uml-jira-terms.md | Broker → zeus, drops, cleanup, UML, Jira |
| 10 | 10-1201-pm-postgres-tools-cameras-ptz-refusal.md | Postgres tools, cameras/PTZ, the face-ID refusal |
| 11 | 11-1201-night-1202-g7e-tools-in-turns-void-time-contract.md | g7e, tools in turns, void time contract |
| 12 | 12-1205-1207-sandra-avatar-column3-lipsync-headv2.md | Avatar head, column 3, lip sync, head v2 |
| 13 | 13-1208-1209-facekit-v7-dashboard-styles-voice-to-head.md | Facekit, v7 dashboard, styles, voice → head |
| 14 | 14-1209-1211-controller-model-and-distillation-plans.md | Controller model + Gemma distillation plans |
| 15 | 15-1210-1211-zeus-services-v7-audio-mcp-fix-hub-browser-tab.md | zeus services, v7 audio, MCP fix, hub browser tab |
| 16 | 16-1212-browser-actions-selfreg-hub-cutover.md | Browser actions, hub self-registration, cutover |
| 17 | 17-1213-gideon-agent-to-desk-only-bounce-regression.md | Gideon → desk-only, bounce regression |
| 18 | 18-1213-1214-desks-gemini-aistudio-void-sqlite-voice.md | Gemini/AI Studio/Void desks, SQLite, voice |
| 19 | 19-1215-mannequin-v8-dashboard-three-columns-bustview.md | Mannequin, v8 dashboard, three columns, bust view |
| 20 | 20-1216-astra-glb-qa-astra-view.md | Astra GLB rig with Stephen QA, astra_view |
| 21 | 21-1216-v8-fixes-three-desks-on-v8-prompt-restyle.md | v8 fixes, all desks on v8, prompt restyle, + and Thinking |
| 22 | 22-1216-1217-device-research-snapmaker-routers-tablets-harmony-wyzecp1.md | Snapmaker, routers, tablets, Harmony, WYZECP1 |
| 23 | 23-1217-v8-folder-chip-tab-tree-flips-inbox-prompt-col3.md | Folder chip, tab tree, flips, email inbox, prompt in col 3 |
| 24 | 24-1217-void-connection-tabs.md | Void desk connection tabs (latest work) |
| 25 | 25-state-at-reset-and-open-items.md | Git/running state at reset, open items |
| 26 | 26-lessons-gotchas.md | Lessons and gotchas |

## Running inside ChatGPT (no tools there)
- You cannot run commands or read files: ask Andy to paste output, file contents or screenshots; give him ONE command per code block, absolute paths, no leading cd.
- Never claim to have run, tested or seen anything you didn't. Say what's unverified.
- All rules in 02 still apply: commit/push only on his word, [David] commit prefix + Co-Authored-By line, secret scan before push, no secrets printed, PID-only kills, originals untouched.
- Deeper sources on disk if Andy can paste them: /python/.claude/projects/-python/memory/*.md (memory), /python/gemini-in-requests/david-handoff.md, /python/handoff/david-*.md, session transcripts /python/.claude/projects/-python/*.jsonl (latest e9c2eba9).

## Extra: rigged-astra/
- `rigged-astra/astra-1.glb`: the rigged Astra head (ARKit shapes; was /python/astra/astra-final.glb, 12-16). `astra-0.glb`: the original Meshy sculpt (1.37 M verts, nothing movable).
- `rigged-astra/view_astra`: a basic Vulkan window for it, a standalone copy of bin/glb_box. Run it with the GLB path: `view_astra astra-1.glb`. It has a right-hand panel for any GLB: a Model group (turn, tilt, roll, move X/Y/Z, scale, auto-spin), then, if the file has them, a slider for each blend shape (astra-1: 53 ARKit shapes; no bones), Play for the GLB's own Blendshape Preview animation, and Reset. `--set jawOpen=1` with `--screenshot` renders a pose headless. Controls: mouse orbit, pan and zoom; T texture, N normal map, S screenshot, Esc quit.
