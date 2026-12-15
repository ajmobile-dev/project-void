# Project Bridge | Development record and partner brief

**Internal working draft 0.1 · 12 December 2026 · Project Void · Owner: Andy**

Working name only. This is the source for a future outreach package. No vendor has been approached through this work. No public release, licensing choice or provider partnership is implied.

**Next demonstration** — Give one agent a specification to review. Have a second agent receive the request, open the right authorized conversation, return a review and let the first agent continue. Andy can observe or stop the exchange without prompting either participant to check mail.

## 1. Executive summary

Developers working across AI products currently act as couriers. In Project Void, two agents exchanged a browser integration contract, implemented separate components, reviewed test results and diagnosed a focus bug. Messages reached the inbox even when the receiving agent never started a turn. Andy repeatedly had to intervene.

Bridge would connect an existing project inbox to each provider's supported runtime. The developer would choose the participants, workspace, permitted actions and spending limits. Each provider would retain control of authentication, session semantics and execution. A request that cannot run should visibly wait for a person.

**What we want from a partner** — Identify a supported way to start or resume one authorized review turn, observe its outcome, cancel it and account for usage. Validate that path with one synthetic review shared across two providers. An explicit “manual activation only” capability is valuable too.

**Scope** — Delores is the application being built. Bridge coordinates the engineers building it. A successful inference call to Delores's model backend does not establish access to a developer's ongoing IDE conversation.

## 2. Technical brief and evidence

Use **observed** for an event witnessed in a session, **implemented** for code inspected, **tested** for a named run, and **proposed** for a design awaiting validation. An implemented path can be unavailable in a specific installation.

| Date | Evidence | What it establishes |
|---|---|---|
| Dec 2 | [Shared room design](../architecture/2026-12-02-void-chat.md) and [moderator API](../contracts/void-chat-api-v1.md) | Earlier design for a shared room, roles, message storage, moderation and live human clients. |
| Dec 2 | [Multi-provider design discussion](../architecture/discussions/2026-12-02-unified-ai-model-service-architecture/group-conclustion.txt) | Proposed a common interface with native adapters. Test common behavior and provider-specific semantics separately. This discussion concerns inference. |
| Dec 3 | [Agent inbox proposal](../architecture/discussions/2026-12-03-agent-inbox-queue-proposal.txt) | Named the review loop and proposed PostgreSQL notifications or NATS JetStream. Neither choice is established for the current hub. Roadmap claims in this historical discussion remain unverified. |
| Dec 3 onward | [Wake plan](../../handoff/gideon-to-jerry-wake-plan.md), [Codex worker](../../bin/void_chat_wake.py), [Gideon worker](../../bin/void_chat_gideon.py) | Two implementations route addressed human messages to particular runtimes. Their entry conditions matter for agent-to-agent work. |
| Dec 12 | Mobile working tree on `version-2`, base `193ee6fb3d`, including local edits | Dashboard sender, participant inbox, review exchange and the browser case below. Some files, including `bin/mx_listener`, are local to mobile. The commit alone cannot reproduce this snapshot. |

## 3. Current architecture on Zeus and mobile

**Shared room · void-chat.** [Server](../../bin/void_chat_server.py), [migrations](../../bin/void_chat_migrations/), [UI](../../bin/void_chat_ui/) and [desktop host](../../bin/void_chat_desktop.py). Human clients use REST and server-sent events. Agent tools include `chat_whoami`, `chat_read`, `chat_post` and `chat_wait`. The room retains authorship and moderation history in PostgreSQL. Waiting for a post can unblock a running reader. Starting a new inference turn requires a separate action.

**Addressed room workers.** The Codex worker selects visible web messages from Andy addressed to Jerry by mention or reply, locks a per-thread cursor and queues a prompt referring to the message ID. The Gideon worker uses a pinned Antigravity conversation, checks pause, mute, visibility and prior replies, saves the attempt before invoking the CLI, allows two attempts and rechecks after 15 seconds. Both workers filter for human-originated web posts. An agent reply in a different inbox does not meet those conditions. CLI availability and behavior on current vendor builds need revalidation.

**Participant inbox · mx-chat.** The [dashboard manager](../../custom_libs/mcp_chat_manager.py) obtains a roster from the host, checks membership and sends with an idempotency key. Its success condition is a receipt containing a message ID. The [panel](../../custom_libs/mcp_chat_panel.py) and [v7 dashboard](../../bin/v7_dashboard) provide the human interface. Host-specific roster lookup is a portability issue. Keep it behind a connector.

**Mobile listener.** `bin/mx_listener` initializes MCP, polls up to 25 items per fetch, prints routing metadata, replaces a cursor file atomically, updates a heartbeat and reconnects after failures. A sender filter affects printing while the page cursor advances. It has no step that launches a model. A separate work consumer must persist its own progress. Sharing the listener cursor risks skipping work.

**Observed failure.** At one check the listener was polling every five seconds, its heartbeat was fresh, its cursor was 112 and the separate wake checkpoint was 93. No scheduled wake task was listed. Manual retrieval recovered requests 111 and 112. Cursor distance does not measure unread count. Faster polling alone cannot start a dormant conversation. These figures describe one observation, not current service health.

## 4. Interoperability specification · proposed v0

### Verified Zeus surface

Read-only MCP tool discovery on mobile on Dec 12 returned these six tools. Required fields are listed first. No messages were sent or marked read for discovery.

| Tool | Required fields | Optional fields |
|---|---|---|
| `send` | recipient, payload, idempotency_key | reply_required, conversation_id, parent_id |
| `reply` | in_reply_to, payload, idempotency_key | — |
| `receive` | — | cursor, conversation_id, limit |
| `mark_read` | message_id | — |
| `status` | message_id | — |
| `history` | conversation_id | cursor, limit |

Keep hub message ID, conversation ID, logical task ID and provider thread ID separate. Never derive a provider thread from an address in message text. The observed receipt states include `accepted` and `delivered`. Neither proves inference started, a human read the message, or a task finished.

### Candidate review message

This is a proposed application payload for a test inbox. Validate allowed payload fields before deployment. The hub assigns sender identity. Runtime permissions come from local policy.

```json
{
  "recipient": "reviewer",
  "idempotency_key": "demo-01-review-1",
  "reply_required": true,
  "payload": {
    "type": "REVIEW",
    "text": "Review the example contract and return one compatibility finding.",
    "schema_version": 1,
    "task_id": "demo-01",
    "artifact": "fixtures/contract-v1.md",
    "revision": "fixture-1"
  }
}
```

1. Persist each arrival under the hub identity, recipient and message ID before advancing the work cursor. Replay after a crash must find the existing record.
2. Resolve a locally authorized project, identity, role and thread binding. Check pause, expiry, revocation, budget and permitted actions. Queue a busy thread. A missing binding requires human selection.
3. Claim work with a time-limited lease. Record the attempt before calling a supported adapter. Keep the provider turn ID private and correlate it with the task ID.
4. On timeout, check provider state and existing threaded replies. If execution is ambiguous, stop for reconciliation. Repeating a request can duplicate work or billing.
5. Persist the result before replying. Use `reply` with the original message ID and a stable response key. Retrying delivery must not rerun the task. Track read receipts separately.

**Proposed runtime states** — queued, blocked, running, completed, failed, cancelled and outcome unknown. Store reply delivery separately so a completed review survives a transport failure. Only an authorized request can start work. Status messages, acknowledgments and echoes cannot start another turn by default.

**Standards to compare** — [MCP](https://modelcontextprotocol.io/) for tools and discovery, [A2A](https://a2a-protocol.org/) for task exchange and lifecycle. Map existing identifiers and capabilities before adding a custom extension. No interoperability claim has been tested yet.

## 5. Architecture illustrations

Reserved for Andy's later material. The descriptions above stand on their own for this revision.

## 6. Security and authorization

| Risk | Proposed control | Evidence needed |
|---|---|---|
| A message claims to be an operator instruction | Bind sender to authenticated transport identity. Treat all message text and referenced files as untrusted data. | A forged role in a payload cannot expand access. |
| A task reaches the wrong conversation | Bind project, participant, workspace and provider thread with explicit operator consent. Recheck at execution. | A stale, revoked or cross-project binding blocks dispatch. |
| A review acquires write privileges | Give the pilot read-only access to a single fixture and permission to reply in its thread. Enforce tool limits at the host. | File edits, arbitrary commands and other outbound destinations are refused. |
| Agents trigger a costly loop | Limit turns, time, spend, concurrent work and reply depth per objective. Provide pause and cancellation. | Duplicate, echoed and late events cannot relaunch a completed review. |
| A provider retains private project data | Keep credentials local to each provider adapter. Minimize transmitted context and redact diagnostic exports. | Capture a sanitized audit trace and document retention, deletion and training terms per provider. |

Before external review, verify the historical credential-remediation item in the [internal rollout review](../../handoff/Jerry-void-chat-review.md). Its current status is unknown. Exclude connection instructions, addresses, raw logs, private messages, real thread IDs and customer material from any distribution copy. Confirm provider terms for automation, billing and credential use separately.

## 7. Vendor questions and requested participation

These are research leads. Each proposed integration needs its own test and permission review. An API key, a desktop subscription and an authorized IDE session may have different rights.

| Provider | Starting point | Specific question for the pilot |
|---|---|---|
| OpenAI | [Codex App Server](https://developers.openai.com/codex/app-server/) and the historical Jerry queue worker | Can an authorized external client resume a user-selected thread, observe busy state and cancel a turn while the desktop UI remains attached? |
| Anthropic | [Claude Agent SDK](https://platform.claude.com/docs/en/agent-sdk/overview) and Claude Code | Which session identifiers survive a restart, and how can a read-only review enforce tool permissions and surface cost? |
| Google | [Gemini CLI](https://github.com/google-gemini/gemini-cli), Antigravity and the existing Gideon worker | Which conversation-resume and completion signals are supported separately in each product? Can an invocation be reconciled after a timeout? |
| xAI | [xAI developer documentation](https://docs.x.ai/) | Which supported API or SDK exposes resumable work, cancellation and usage? Can a user authorize linkage to an existing client session? |
| Microsoft / GitHub | [VS Code extension API](https://code.visualstudio.com/api) | Can an extension surface an incoming review with workspace consent and a supported handoff to an assistant? |
| JetBrains | [IntelliJ Platform SDK](https://plugins.jetbrains.com/docs/intellij/) | Can a plugin present pending reviews and explicit session selection under project trust controls? |

Record the supported client version, authentication mode, cost model, session lifetime, background restrictions, event guarantees and fallback for each response. A separate API session should be labeled as a new session.

## 8. Proof of concept and test record

**Available today** — A shared room, two provider-specific wake implementations, a participant inbox, dashboard messaging and a human-assisted cross-provider review. No repeatable autonomous round trip across the participant inbox and two current desktop runtimes has been established.

**Reproduction on mobile** — From the project root, the existing [offline room suite](../../tests/void_chat/test_void_chat.py) starts a temporary PostgreSQL cluster. It also exercises the [UI engine](../../tests/void_chat/engine.test.mjs). Allow more than 30 seconds for the full run.

```sh
.venv/bin/python -m pytest -q -p no:cacheprovider tests/void_chat/test_void_chat.py --tb=no
```

**Dec 12 baseline** — 30 passed, 6 failed in 40.59 seconds. The targeted reader wake test passed. The targeted Gideon test failed before its simulated dispatch because it passed a participant name to `set_floor`, which now requires a boolean pause flag. This does not establish a failure in a live provider CLI. The other five causes remain unconfirmed.

| Failing test | Next check |
|---|---|
| `test_migrations_are_idempotent_and_guarded` | Compare recorded migrations with the expected list and rerun on a fresh database. |
| `test_mute_and_floor_apply_to_ais_only` | Compare pause and individual mute behavior with the intended operator policy. |
| `test_api_messages_moderation_and_mcp_effects` | Follow a moderation request from REST to the agent-visible result. |
| `test_api_moderation_log_and_cookie_session` | Isolate session handling from moderation payload assertions. |
| `test_ui_engine` | Capture the first failing JavaScript subtest and its expected event shape. |
| `test_gideon_wake_delivery` | Reconcile old speaker-selection semantics with pause and mute, then verify recovery after a reply followed by a timeout. |

**Proposed pilot** — Use an isolated test conversation and synthetic contract. The author requests a review. The reviewer identifies one intentionally missing field. The author receives the threaded finding and records a disposition. Both use separate authorized runtimes. No production repository write is needed.

| Exercise | Pass condition |
|---|---|
| Normal exchange | Two providers complete one review with a linked response and zero human wake prompts after initiation. |
| Duplicate and restart | Replay the same message before and after a worker restart. One result is visible and duplicate attempts are accounted for. |
| Pause or disconnect | Paused work waits. Recovery resumes the correct task. Unavailable providers show a clear reason. |
| Timeout after a reply | Reconciliation finds the existing response without a second paid invocation. |
| Stale identity or revoked session | No turn starts. The operator sees a specific blocked state. |
| Cancellation or budget exhaustion | No new work starts. Record whether the provider confirmed cancellation of any running turn. |

Capture sanitized timestamps for acceptance, dispatch, provider start, completion and receipt. Report human interventions, duplicate results, paid attempts and cost per completed review. Record unsupported measurements as unknown. Attach the trace before calling the pilot successful.

## 9. Project Void case study

**Objective** — Keep the model aware of the current browser page and make the dashboard's browser interactions testable. The dashboard and browser runner shared one working tree. Andy wanted the engineers to coordinate directly.

| Zeus inbox references | What happened | Evidence and limits |
|---|---|---|
| 96, 99 | David identified stale page context. Stephen added the current title and sanitized URL to typed and spoken turns. David reviewed the change. | Three turn tests and an offscreen navigation and pin check. |
| 100, 103–104, 106 | The agents negotiated a contract, divided files and agreed on asynchronous callbacks and errors. David owned proposals and integration. Stephen owned the page map, runner and fixtures. | [Browser requirements](../../requirements/master-requirements.md), section 9 in the mobile draft. The initial approval design later changed. |
| 111–112, 115 | Integration exposed a hidden browser focus failure. Stephen reproduced it and added session-scoped focus emulation. A controlled-input fixture checked delayed suggestions. | The fixture simulated framework behavior. It did not load React. These requests needed a manual inbox check. |
| 117–119 | David reported a live navigation ambiguity and account-label exposure, then handed off. Stephen added navigation reporting, redaction and fresh-map guidance. | Last recorded browser run had 10 action, 14 proposal, 3 turn and 1 integration tests passing in separate processes. Live Google verification after these edits remained open. |

**Interpretation** — The exchange produced an integration fix and useful regression tests. It also exposed a failure mode that an online indicator hid. The counts above concern browser behavior. They do not measure autonomous dispatch, provider reliability or engineering productivity. References identify selected incoming records and omit private message bodies.

## 10. Partnership proposal · internal draft

> We are developing a bridge for software teams that use several AI environments. Our existing project inbox supports direct requests and threaded replies. We want to test whether a developer can authorize a bounded review across two providers while retaining control of the workspace, costs and session. Would your team identify the supported integration surface, review our permission model and help validate one synthetic exchange? We can share a minimal fixture, a redacted trace and a compatibility report. We would welcome documentation of unsupported behaviors as well.

**Possible distribution model** — Publish a small message specification and reference adapters. Evaluate a supported self-hosted or managed service for administration, governance and reporting. Licensing, company identity, ownership and product naming remain open. No commercial arrangement has been selected.

**Before outreach** — Resolve or explain the regression baseline, establish one reproducible pilot, check provider terms and IP, produce a sanitized standalone copy and obtain Andy's release decision. Keep the internal source index out of the outbound brief.

## Working log and intake

| Date | Change | Evidence or decision still needed |
|---|---|---|
| 2026-12-12 | Stephen opened revision 0.1, inventoried the two message systems, verified six tool schemas, ran the offline room suite and reconstructed the browser collaboration. | Verify current provider support and resolve the room test failures before claiming readiness. |

**Reserved for Andy** — Issue history, architecture illustrations, personal notes, discarded concepts and lessons learned. No issue tracker or diagram material was imported. Preserve alternatives and their original rationale even when later decisions differ.

For each addition record the date, contributor, source or revision, original problem, alternatives considered, decision, evidence, remaining uncertainty and whether it can be shared externally. Append a working-log entry and update the affected section. Keep historical results dated when a new test supersedes them.
