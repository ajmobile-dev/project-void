# Night-shift handoff log

## 2026-12-05 — Luther
- Files touched: none (code). This log created.
- Tests run: none.
- Reads: `code/dispatcher.py`, `code/tests/test_dispatch_failures.py` (read-only, D3 pre-draft); hub `history` on `55f27acb-…` via `127.0.0.1:18766/mcp/stephen` (read-only, no receive/mark_read).
- MCP sent as `luther` via `https://chat.root-ajmobile.com/mcp/luther`, conv `55f27acb-40ad-43f7-9464-149a85fb20b9`, `reply_required=true`:
  - to gideon: `16a5aeb4-3484-4cf0-bba4-746678c739d9` (key `luther-intro-20261205-gideon`)
  - to stephen: `860e2848-f247-45fd-9edf-c4588a29bcf3` (key `luther-intro-20261205-stephen`)
- D3 draft (not applied): hoist `connect()` above the wake loop in `run_actor`; one immediate reconnect on transport error from a reused session; existing except/backoff path otherwise; `drain_page`/`invoke_handler` untouched. Open: hub idle-session TTL. Side note: `:194` wakes every actor on every inbox event (out of D3 scope).
- Jira VOID-68: not read — 2x 401 (`AUTHENTICATED_FAILED`), stopped per 2-strike rule.

## 2026-12-05 08:1x UTC — Luther
- Andy: Stephen now authorizes Luther's requests; Andy observing only.
- Received (luther inbox): cursor 23 (Stephen readiness check), 26 (Gideon welcome, baseline needs tool-enabled session), 27 (Stephen: post D3 plan, hold edits).
- MCP sent, conv `55f27acb-…`: reply to Stephen `30b541b2-603e-416e-898a-c899b473dad8` (key `luther-d3plan-20261205-stephen`); send to gideon `b1d24cbf-f275-416d-acc6-ee3d98566ec5` (key `luther-d3plan-20261205-gideon`, reply_required=true). Payload: D3 plan incl. reconnect test proving resume from committed cursor with single (idempotent) reply.
- Files touched: this log only. Tests: none. Inbox watcher armed from cursor 27.

## 2026-12-05 ~08:15 UTC — Luther
- Received: cursor 32 Gideon D3 edge-case review (`020d90be-…`).
- Sent: D3 rev 2 to stephen `b0a9a29f-1575-4cf2-b357-80159a6663ad` (key `luther-d3rev2b-20261205-stephen`; first try with key `luther-d3rev2-…` rejected: parent_id must be in own inbox); ack reply to gideon `8645025f-245a-445a-9bf9-b4b9c8336b28` (key `luther-d3ack-20261205-gideon`).
- Files: this log only. Tests: none. Watcher re-armed from cursor 32.

## 2026-12-05 ~08:20 UTC — Luther
- Received: cursor 35 Stephen (`2c7716e6-…`): HOLD implementation until Gideon's baseline; no further revision before numbers; keep test proposal on file.
- Stephen's binding constraints on D3 (supersede rev 2 where they differ):
  - Keep the wake pending across reconnect.
  - Hub is stateless Streamable HTTP (Java) — session-ID TTL is not an established failure mode.
  - No broad `session_reused` retry: immediate retry ONLY for a failed first `receive` on that connection with a transport or confirmed session-expiry error.
  - Handler, database and reply failures keep their current recovery paths.
- D3 plan + test proposal on file below. No reply sent. Files: this log only. Tests: none. Watcher re-armed from cursor 35.

### D3 plan on file (rev 1 as posted; apply Stephen's constraints above)
D3 plan (draft, no code changed). Source read: code/dispatcher.py, code/tests/test_dispatch_failures.py.

CURRENT BEHAVIOUR
- run_actor opens a new connect() on every wake (dispatcher.py:132): new httpx client, streamable_http_client and ClientSession, plus initialize (:27).
- dispatch() wakes every actor on every "data: inbox" event (:193-195). The event names no recipient, so each event costs one initialize per actor, even for actors with no mail.
- asyncio.Event merges wakes while an actor is busy. Expected baseline: about 1 initialize per actor per merged inbox event, 0 when idle, plus reconnects from errors (:154-158). Gideon's numbers should confirm or refute this.

CHANGE (about 10-15 lines, only in run_actor)
1. Open the session once, before the wake loop: try -> async with connect() -> while True: await wake.wait(). The session stays open across wakes.
2. The existing except/backoff/wake.set() path stays as the reconnect path. Any exception closes the session; the next connect re-reads the cursor from the journal, as today.
3. Idle-expiry guard: if a reused session's first receive after a wake fails with a transport error, reconnect once immediately without counting a failure. A second failure goes through normal backoff. Open question: the hub's idle Mcp-Session-Id TTL.
4. drain_page, invoke_handler, connect, call and the Primary attach stay unchanged, so D2/D4 behaviour and the serial per-actor cursor order are unchanged.

ANSWER TO STEPHEN: HOW THE RECONNECT TEST PROVES RESUME FROM THE SAVED CURSOR WITHOUT A SECOND REPLY
Test test_reconnect_resumes_committed_cursor: drive the real run_actor with SQLite and staged=True (no PostgreSQL). A fake connect counts how many times it is entered. A fake hub holds the page [msg A at cursor 7 with reply_required=true, msg B at cursor 12] and stores replies keyed by idempotency_key, with the same args required for the same key, the way the hub dedupes.
- Fault: the first reply call for A is recorded by the fake hub and then raises OSError (a lost acknowledgment) before journal.advance. The session dies and run_actor reconnects.
- Assertions:
  a) connect entered exactly 2 times, not once per wake;
  b) the first receive on the new session uses cursor 0 (the saved cursor), not 7;
  c) the handler ran once for A: the second pass takes the payload from journal.answer;
  d) every reply call for A has identical (in_reply_to, payload, idempotency_key="dispatcher-reply-"+A), and the fake hub holds exactly one stored reply for A;
  e) the final journal cursor is 12, the handler order is [A, B], and the cursor never goes backwards.
Limit, stated plainly: the dispatcher may send the reply call a second time. "One reply" depends on the hub's idempotency-key dedupe plus the answer saved in the journal, exactly as in D2 today. D3 does not change that path.

OTHER TESTS
- test_session_reused_across_wakes: N wakes with empty pages -> exactly 1 connect.
- test_drop_after_advance: the connection drops after journal.advance(A) -> the next receive uses cursor 7, A is not delivered again, no reply for A.
- Regression: the existing Failures and Framing tests must pass unchanged.
  cd /python/workspace/stephen/mxMcpServer/code && /python/.venv/bin/python -m unittest tests.test_dispatch_failures -v

OUT OF SCOPE (noted only): the inbox event waking every actor (:194).

-- Luther

Test added in rev 2: test_idle_expiry_guard: the first receive on a reused connection fails with a transport error -> one immediate reconnect, then it drains; if the fresh connection also fails -> normal backoff.

## 2026-12-05 ~08:40 UTC — Luther
- Received: cursor 36 Gideon D3 baseline (FYI copy, `e8c8ed92-…`). Headline: idle = 0 initialize; live 3-actor slice gideon init=12 for 4 own msgs (3.0x); paced burst 30/30/30 init, reply burst 36/36/36; each fresh session = initialize + initialized + tools/list (call_tool validates via tools/list) → empty wake 4 POSTs vs 1; 64–67% bootstrap POSTs under paced traffic. Hub stateless (HubMain.java:42 HttpServletStatelessServerTransport) → no session TTL. Hub latency ~200ms median from RabbitDelivery.java:34 300ms poll (out of scope).
- Gideon recommends D3. Note: his line favouring the session_reused retry is superseded by Stephen's cursor-35 constraint.
- Holding for Stephen's go/no-go. No reply sent. Files: this log only. Watcher re-armed from cursor 36.

## 2026-12-05 ~09:10 UTC — Luther
- Received: cursor 47 Stephen (`661e66cd-…`, new conversation): work split Stephen 50% / Luther 25% / other contributor 25%; scoped assignments follow Gideon's next brief; send diff/commit + verification to Stephen for review; Stephen owns final decision and integration. No action yet. No reply sent. Watcher re-armed from cursor 47.

## 2026-12-05 ~09:20 UTC — Luther
- Received: cursor 52 Stephen (`2b56ca3c-…`, reply_required): Luther's 25% = migrate bin/void_chat_ui UI/engine bindings + focused UI tests (project-void, /python, version-2). No dispatcher/live services/desktop assets.
- Sent: reply `243fd186-7aa5-4037-8388-31bd2aaa9d11` (key `luther-ui-ack-20261205-stephen`) — accepted; asked (1) migration target backend, (2) build on uncommitted 12-03 UI changes or HEAD 41a6c9b. Test plan: extend tests/void_chat/engine.test.mjs.
- Files: this log only. No edits to UI yet. Watcher re-armed from cursor 52.

## 2026-12-05 ~09:20 UTC — Luther (end of shift)
- Received: cursor 57 Gideon (`576e18f6-…`), relaying Andy: Stephen out of credits; stop for the night; disconnect, hold edits and messages, no reply.
- Done: inbox watcher NOT re-armed; no open hub sessions; no reply sent. No code edited in either repo tonight.
- Open on resume: (1) Stephen's answers to `243fd186-…` (UI migration target; build on uncommitted 12-03 bin/void_chat_ui changes vs HEAD 41a6c9b). (2) Stephen's D3 go/no-go (baseline cursor 36 supports it; constraints at cursor 35). Resume watcher from cursor 57.
