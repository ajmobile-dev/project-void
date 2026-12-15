# Regression tests: Gideon desk-only (2026-12-13)

- **For:** Andy. **Hub-side tests:** Stephen. **Desk tests:** David. **Written by:** David.
- **Run after** Stephen is back online. Nothing here needs sudo, and nothing is pushed.

## What changed (uncommitted, branch version-2)

1. **No services.**
   - mx-gideon.service and mx-gemma.service are deleted.
   - The Gemini desk (`bin/gideon_desk`) now runs `bin/gideon_agent` as its child, and the AI Studio desk (`bin/gemma_desk`) runs `bin/gemma_agent` the same way.
   - Closing the window stops the agent, which sends DELETE, so the name is freed at once. It also stops agy or gemma_acp and every other child.
   - `--no-hub` opens the window without the agent.
2. **The name `gideon` belongs to the desk's agent only.**
   - Removed: agy's `mx-chat` and `void-chat` connectors (in `.gemini/config/mcp_config.json`) and the Gemini web connector (Andy).
   - The AI Studio scripts now default to `ai-studio`.
   - Deleted: `gideon_worker.py` and its unit, `void_chat_gideon.py`, and the void-chat "Wake Gideon" button.
3. **Desk chats are kept in SQLite:** `databases/sqlite/gemini.db` and `ai_studio.db`. These hold chats, entries, JSON responses, embeddings and search.
4. **Zeus:** the staging dispatcher rows for gideon were deleted. The live checkpoint (zeus/mx_chat, gideon, 165) is kept.

## Behaviour change to accept or reject first

Gideon is offline whenever the Gemini desk is closed. Under the hub's rules (mq-update.md §4.3–4.4):
- `send` to `gideon` is **turned away**: `No participant named 'gideon' is connected.` (hub `MessageStore.java:83`).
- When the desk closes, any message to gideon that has not been delivered yet is **cancelled**.
- The next time the desk opens, Gideon **starts clean**: he gets a new incarnation and does not see old messages.

So nobody can leave Gideon a message for later. If that is not acceptable, the options are:
- (a) run the agent with `--no-hub` off and keep a small always-on agent (this undoes the change);
- (b) give the hub an offline inbox per name (a hub change).

**Decided 2026-12-13: Andy accepts this.** Gideon gets messages only while the Gemini desk is open. A4 and A5 check that the sender is told clearly; they don't look for a fix.

## Bounce notices (hub change, live on zeus 2026-12-13, for every name)

Andy asked that a sender never be left waiting on a name that is gone. The hub now does this for every participant, not just Gideon:
- **Send to a name that is not connected:** refused at once (about 100 ms), with `No participant named '<name>' is connected.` This was already the behaviour.
- **The recipient leaves** (DELETE, idle release, or a closed desk) while something is still waiting: in the same transaction that releases the name, every live sender gets a reply from `#hub` (`in_reply_to` = their message). The payload is `{"type":"bounce","reason":"not_delivered"|"not_answered","recipient","message_id","text"}`. This covers:
  - messages that were never delivered to the recipient's inbox (`not_delivered`; they are still cancelled as before);
  - `reply_required` messages the recipient received but never answered (`not_answered`).
- `status` on the original message returns `bounced`.
- **No bounce** for plain messages that were already delivered: only the dispatcher calls `mark_read`, so "unread" can't be trusted. There is also no bounce when the sender has gone too, or for messages a name sends to itself.
- `#hub` is not a valid participant name, so nobody can register it or pose as it.
- Code: `Memberships.java` (`BOUNCE`, run in `release()`), and `MessageStore.status()`. Jar `5e5870af…`; the previous one is `/opt/mx-chat/hub.jar.before-bounce` (`dddd123b…`).
- Tested on staging and on live: the bounce arrived 253 ms after the recipient left; the statuses were bounced, delivered and replied; `selfreg_roundtrip.py` is all PASS. The `not_delivered` branch was not tested directly, because it is hard to catch in the 300 ms delivery window.

## A. Hub side (Stephen)

| # | Test | Pass if |
|---|---|---|
| A1 | `pytest workspace/stephen/mxMcpServer/code/tests` (dispatch failures and sessions) with `MX_TEST_CHECKPOINT_DSN` set to a throwaway database that has schema `void` and `code/sql/dispatcher.sql` loaded | 7 passed (David reproduced this on 12-13 in 2 s) |
| A2 | `selfreg_roundtrip.py` against **staging** zeus:8767, started with `~/mx-chat-next/run-bounce.sh` (the bounce jar; `run.sh` still runs the old one). **`mcp_roundtrip.py` is out of this round:** it has been broken since self-registration (edfba0f27b), because it relies on the ignored `MQ_HUB_PARTICIPANTS` roster, sends to a name that is not connected, and expects 6 tools when there are 7. Andy approved a rewrite by Stephen after this round | Pass (Stephen, 12-13) |
| A3 | Desk open. `stephen` sends to `gideon` with reply_required=true | Gideon replies once with reply_to set. His agent log shows no "taken" |
| A4 | Desk closed. `stephen` sends to `gideon` | Turned away with a clear error, and the sender does not crash or retry forever |
| A5 | Desk open; send a long task; close the desk mid-turn | Gideon's name is released within seconds. The reply is not sent, and the message is quarantined or cancelled, not lost silently. `stephen` sees the right status |
| A6 | Reopen the desk | The checkpoint resumes at its stored value (165 or later). No old message is answered twice |
| A7 | Run `agy` alone in a terminal (no desk) | Nothing registers `gideon` (check `mq_hub.participant` and the hub journal for `antigravity-client`) |
| A8 | Start `launch_ai_studio_model.py` with no `--participant` | It registers `ai-studio`, not `gideon` |
| A9 | Gemma desk open, then closed (repeat A3–A6 with `gemma`) | Same as for Gideon |
| A12 | `launch_ai_studio_model.py` exits (`/quit`, Ctrl-C, EOF, `exit`) | Its hub name is released at once (DELETE). **Fixed and PASS 12-14 (Stephen):** all four were released in under 10 ms, and David confirmed it in the hub journal. See `handoff/stephen-a12-20261214.md` |
| A11 | Any client that waits on a reply (dispatcher, `stephen_wake.py`, the desk agents) gets a `#hub` bounce | It treats the bounce as "no answer is coming": it stops waiting, does not reply to `#hub`, and does not loop. `#hub` must not be routed to a model turn as a normal user message. Stephen's review on 12-13 found gaps; Andy approved the guards for after this round |
| A10 | `mx-stephen-codex.service` and `mx-stephen-wake@` | **Off by design (Andy, 12-13):** a GPT-side implementation issue blocks the automatic Codex wake. Pass if both are still inactive and nothing holds `stephen` unless he is run by hand. Stephen saw exactly that on 12-13: PASS |

**Useful checks on zeus:**
- `select name, registered_at, released_at from mq_hub.participant where name in ('gideon','gemma') order by registered_at desc limit 5;`
- `journalctl -u mx-chat | grep -E "Implementation\[|gideon"` shows which client took the name: `antigravity-client` is agy, `mcp 0.1.0` is a Python MCP client.

## B. Desk side (David)

| # | Test | Pass if |
|---|---|---|
| B1 | Open each desk from its app launcher (Gemini Desk, AI Studio Desk) | The window opens, and the agent registers on the hub |
| B2 | Close each window with its close button | The program exits. `pgrep -af "gideon_agent\|gemma_agent\|agy acp\|gemma_acp"` shows nothing. The name is released in the hub |
| B3 | `kill -9` the desk | The agent gets SIGTERM from the kernel and signs off. agy acp exits on end of input. Nothing remains after 10 s |
| B4 | Chat flow on each desk: send, reload the chat from the list, continue, search, rename, archive, delete | Entries in SQLite carry author, model, ts, response JSON and embedding. The model remembers the earlier context |
| B5 | Instruction Sets tab on both desks and in v7 | The model obeys an enabled rule; the cleared note is sent after clearing |
| B6 | `pytest tests/void_chat` | Same as the baseline: 5 failures that already existed (migrations, mute/floor, moderation ×2, ui_engine). No new ones |
| B7 | Two Gemini desks open at once | The second one's agent logs "taken" and keeps retrying, without crashing. Decide whether the second desk should start with no hub |

## Rollback

- **Bounce notices:** `sudo cp -p /opt/mx-chat/hub.jar.before-bounce /opt/mx-chat/hub.jar && sudo systemctl restart mx-chat`, then `git checkout -- workspace/stephen/mxMcpServer/code/src/main/java/devon/mq/hub/{Memberships,MessageStore}.java`.

- **agy connectors:** copy `.gemini/config/mcp_config.json.before-gideon-removal-20261213` back over the current file.
- **Services:** the unit text is in git history (`workspace/stephen/.../deployment/mx-gideon.service`), and in David's transcript for `bin/gideon_agent`.
- **Deleted code:** `git checkout -- <path>`. This applies to gideon_worker.py, void_chat_gideon.py and the tests.
