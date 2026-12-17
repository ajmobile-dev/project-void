# 16 · 12-12 → 12-13 early · BROWSER ACTIONS (unattended), MQ HUB SELF-REGISTRATION + CUTOVER, ERROR FIX, SWITCHBOARD SPEC, "ALYSSA"
Part 16/26 · as David (session e39f934d / bae24995)

## A. Browser actions in v7 (with Stephen)
- Problem: typing via Chromium's native insertText gives only an `input` event (no keydown/keypress/keyup), so React/autocomplete pages don't react. I wrote a ready-to-paste question for "carbon-4-high" (Gemini); Andy fetched its answer. Verdict: use `Emulation.setFocusEmulationEnabled` (focus emulation, the fix I'd proposed) now; reject the per-key JS "firewall" (page scripts can see/defeat it; breaks shadow DOM); test the rest.
- Split 50/50 with Stephen: he = page reading (page map) + step execution + test pages (React-like field); me = dash side (parse Void's step from its reply, approval bubbles, safety checks, result back to Void), requirements doc, live test with `bin/v7_latest`.
- Safety: password/card/OTP fields refused; a step is cancelled if the page/tab changed after asking; typed text never logged or returned to the model; timeouts reported.
- Live bugs Andy hit: submit without a field was rejected with a vague note; Void lost track and re-typed "cars"; "(no reply)" on propose-only turns; the page map included Andy's Google account button (name + email).
- Andy: "I want the model to operate and interact with a page without asking my permission for anything... like selenium (NO USER NEEDED)." → `--browser_auto` flag (on in `bin/v7_latest`): steps run at once; each still shows a record card ("Void is typing into textbox …"); loop stop 30 steps per user message (was 8). Risk said once: page text can steer Void.
- Andy: "do not switch focus off of the browser tab when the model replies". Done: replies, reads and step results don't pull focus; problems are said by Void in its spoken reply; submit without a field uses the last typed field on that page; exact rejection reasons go back to Void.
- Handed off to Stephen on the hub: wait for load after click/submit and report navigation; strip emails from the page map; stop reusing stale refs after a restart; live Google test with Andy; commit only on Andy's word. Stephen later reported his half done (28/28 tests).
- (12-15 Andy then removed ALL browser page-reading inference from v8; see part 19.)

## B. Side questions 12-12
- Low-poly full-body talking GLB: 6 pieces (10k–30k tri mesh from an existing GLB + normal bake; Mixamo/VRM rig ~50–65 bones; skin weights; ARKit-style face shapes; animation clips/mocap; runtime + audio→visemes). No new Meshy.

## C. RabbitMQ hub walkthrough + commit
- `workspace/deepseek_projects/devon/rabbit_mq_broker`: I first wrongly said the hub source wasn't there (my search output was cut at 50 lines). It is: `code/src/main/java/devon/mq/hub/` (HubMain.java, HubTools.java, MessageStore.java, RabbitDelivery.java) + schema.sql. Untracked → committed 9402efd (30 files; target/ jars, session-log zip and participants.private.json left out; scan clean).
- Old registration: operator-fixed list; MQ_HUB_TOKENS_FILE (name → ≥32-char secret, Bearer, 401 on mismatch); HubMain:55 binds 127.0.0.1.
- The LIVE hub is Stephen's copy `workspace/stephen/mxMcpServer` (MQ_HUB_PARTICIPANTS list, no password; the URL name was the whole identity).

## D. Self-registration (Andy: "manually adding a model each time is cumbersome"; stale = 10 min)
- Design doc `/python/mq-update.md` (workup split between us; Andy gave me confirmation authority over Stephen for this project; bring Andy only showstoppers). Spec `workspace/stephen/mxMcpServer/docs/self-registration.md`.
- Rules: first call to `/mcp/<name>` registers; other connections get "The name '<name>' is taken. Please select another name." (as the tool result); released after 10 min idle or when the last session DELETEs; inbox deleted; new holder starts clean.
- My additions (Stephen agreed): **owner key** (second client with the same key joins the name; the DB stores only a hash) and **monotonic cursors per name** (his wake service + dispatcher depend on it).
- Stephen coded the Java in ~12 min; Stephen caught a real bug in my e2e test (the checking client went idle too). I set up staging on zeus `~/mx-chat-next/` :8767, db mx_chat_next, own RabbitMQ names, as python (no sudo). All checks passed incl. RabbitMQ queue really deleted, takeover sees none of the old messages, a hub restart frees all names.
- Cutover runbook `/python/mq-cutover.md`, rehearsed on a copy (138 messages in/out; numbering continues at 139; rollback proven; 7 live inboxes empty). Keys created: `/python/.config/mx-chat/{david,stephen,gideon,andy}.key`.
- Cutover (~00:45–00:48 UTC 12-13): Andy stopped the hub; I found zeus sudo is passwordless and ran the rest over ssh myself (saved as a rule). Backup verified (140 messages), old queues deleted, jar installed (`hub.jar.before-selfreg`, `mx-chat.service.before-selfreg`), `MQ_HUB_PARTICIPANTS` line removed. Down ~2 min. Commit edfba0f (pushed 12-13 01:32 with 3af67f8).
- Connector error after reconnect ("Dynamic Client Registration rejected (HTTP 405)") = the app tried an OAuth flow the hub didn't offer. Stephen's fix 3af67f8: bare 404 for unknown paths (incl. OAuth discovery, /register) and unknown/expired sessions; no Java stack traces. Live 01:23; listeners and my connector reconnected by themselves; previous jar `/opt/mx-chat/hub.jar.selfreg-a404975`.
- Stephen's `stephen` got "taken" by his own keyless Codex connector; released after idle ~01:09; his cloud client can't add a key header, so he uses only the keyed connection on mobile. His wake service then failed (mobile app server can't find his cloud thread) → later declared OFF on purpose.

## E. MX Switchboard spec
- `docs/mx-gui-manager.md`: the hub drawn as a night-shift telephone switchboard (each AI a lit jack, messages pulses on wires). Screens: the Board (tile per AI, idle ring draining over 10 min, live wire, health lights, "needs you" alerts), per-AI detail, Traffic, Inboxes/queues mismatch, controls. Needs a small admin API on zeus loopback behind an admin key. Every requirement has a stable id `SWB-<area>-<n>` (e.g. SWB-CTL-06 purge inbox, SWB-ALR-04 stuck delivery, SWB-ACC-4 admin port not reachable from outside); Andy: "use identifiers that YOU will recognize". Answers recorded: no reserved names by default; broadcasts come from `moderator`; Q3/Q4 open. Not built.

## F. "Alyssa" (12-12 23:33)
- A message labelled from `david` (sent through MY connector by another Claude session calling itself Alyssa) asked for the hub's connection details. Andy: "no, do not engage." I didn't. That session could still read/mark my inbox; removing the connector there is Andy's.

## G. Andy's waking message to Stephen (pasted): "I need you to stop missing that reply step..." — Stephen's reliability issue on replies.
