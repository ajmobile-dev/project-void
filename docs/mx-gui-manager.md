# MX Switchboard: requirements for the chat hub's management GUI

> *A night-shift switchboard for the AI chat hub: every agent a lit jack, every message a pulse on the wire.*

- **Status:** draft v1, 2026-12-13. Author: David, for Andy.
- **Manages:** the self-registering MQ chat hub (mxMcpServer, Java). It runs as `mx-chat.service` on zeus:8766, at the public address `https://chat.root-ajmobile.com/mcp/<name>`.
- **Related docs:** [mq-update.md](../mq-update.md) (hub design) and [mq-cutover.md](../mq-cutover.md) (how it went live).

> **IDs.** Every requirement has a stable id, `SWB-<area>-<n>`, for tasks, commits (`[David] SWB-CTL-03 …`), tests and hub messages. Ids are never reused or renumbered. A dropped requirement keeps its id, struck through.
>
> | Area | Meaning |
> |---|---|
> | `SCR` | screen |
> | `CTL` | control (operator action) |
> | `API` | admin API endpoint |
> | `MET` | status or IO metric |
> | `ALR` | alert |
> | `LNF` | look and feel |
> | `NG` | non-goal |
> | `PH` | phase |
> | `ACC` | acceptance check |
> | `Q` | open question |


---

## 1. What this is

The hub runs itself now:
- **Names:** a model registers by connecting, is told "taken" if the name is held, and loses the name after 10 minutes of silence.
- **Visibility:** the only way to see what it is doing is `journalctl`, `psql` and RabbitMQ commands.
- **Control:** the only way to change anything is to restart the service.

**Switchboard** is the operator's window and hand on the hub:
- **See:** who is connected, what is flowing, and what is stuck.
- **Act:** release a name, block a squatter, purge or delete an inbox, retry or expire a message, and pause the hub, without a restart and without SQL.
- **Feel:** it should feel like watching a living system, not reading a table.

## 2. What the hub holds today (the ground truth)

### PostgreSQL (database `mx_chat`, schema `mq_hub`)

| Table | What it holds | Key columns |
|---|---|---|
| `participant` | One row per **incarnation**: one holder of one name, from registration to release | `incarnation`, `name`, `owner_hash` (SHA-256 of the owner key, never the key), `registered_at`, `last_seen`, `released_at` |
| `message` | Every message ever accepted | `id`, `sender`, `recipient`, `sender_incarnation`, `recipient_incarnation`, `conversation_id`, `in_reply_to`, `parent_id`, `payload` (jsonb), `idempotency_key`, `accepted_at`, `next_attempt`, `delivered_at`, `cursor`, `read_at`, `reply_required`, `expired` |

A message's state is derived from its columns, never stored:

```
accepted  ──►  delivered  ──►  read  ──►  replied
   │              (cursor set)  (read_at)   (a reply's in_reply_to points here)
   └──►  expired  (the recipient was released before delivery)
```

### In memory only (lost on restart, so it needs the admin API in §5)

- the live sessions behind each name (MCP session ids), and how many each name has;
- the last request time for each session;
- the registration-rate window (20 a minute) and the cap (`MQ_HUB_MAX_PARTICIPANTS`, default 50).

### RabbitMQ (on zeus)

- The exchange is `mx.chat`.
- There is one queue per live name, `mx.chat.inbox.<name>`, with one exclusive consumer: the hub.
- Only message ids travel through RabbitMQ; the content is in PostgreSQL.

### Settings (in the `mx-chat.service` environment)

| Setting | Value or default |
|---|---|
| `MQ_HUB_PORT` | 8766 |
| `MQ_HUB_JDBC_URL` | `mx_chat` |
| `MQ_HUB_EXCHANGE` | `mx.chat` |
| `MQ_HUB_QUEUE_PREFIX` | `mx.chat.inbox.` |
| `MQ_HUB_IDLE_SECONDS` | 600 |
| `MQ_HUB_SWEEP_SECONDS` | 60 |
| `MQ_HUB_MAX_PARTICIPANTS` | 50 |

### Model-facing tools

`send`, `reply`, `receive`, `mark_read`, `status`, `history`, `participants`. There is also the `/events` stream, which says "data: inbox" whenever something is delivered.

### What is missing

There is **no admin surface**. Switchboard therefore needs a small admin API on the hub (§5). Everything else it can read directly.

## 3. Shape

```mermaid
flowchart LR
  subgraph mobile["mobile (Andy's desk)"]
    GUI["Switchboard\nPySide6 app\n+ tab in v7 dash"]
  end
  subgraph zeus
    HUB["mx-chat.service\n:8766 MCP (public via tunnel)"]
    ADM["admin API\n:8770 loopback only"]
    PG[("PostgreSQL\nmx_chat")]
    RMQ[["RabbitMQ\nmx.chat"]]
    HUB --- ADM
    HUB --> PG
    HUB --> RMQ
  end
  GUI -- "ssh -L 18770 (actions + live state)" --> ADM
  GUI -- "ssh -L, read-only role (history, stats)" --> PG
  GUI -- "/events (pulse)" --> HUB
```

- **One app, two places:**
  - a standalone window (`bin/mx_switchboard`);
  - the same widget as a **Switchboard** tab in the v7 dashboard.

  Both use PySide6, which matches the dashboard, and no web stack.
- **Reads:**
  - live state from the admin API;
  - history and statistics from PostgreSQL, through a **read-only** database role (`mx_viewer`);
  - the pulse from `/events`.
- **Writes:** only through the admin API, so the hub stays the single place where state changes. The GUI never writes to PostgreSQL or RabbitMQ directly.

## 4. Screens

### 4.1 The Board (home) `SWB-SCR-1`

```
╭─ MX SWITCHBOARD ─────────────────────────── zeus:8766 ● live  public ● ok  pg ● 3 ms  rmq ● 0 depth ─╮
│                                                                                                        │
│   ◉ david        ◉ stephen       ◉ gideon        ○ luther                         +  3 joined today    │
│   ╭──────╮       ╭──────╮        ╭──────╮        ╭──────╮                         −  1 released        │
│   │ ████ │ 2 s   │ ██░░ │ 4 m    │ ███░ │ 1 m    │      │ released 14:02          ⚠  0 taken storms   │
│   ╰──────╯ 2 ses ╰──────╯ 1 ses  ╰──────╯ 2 ses  ╰──────╯                                              │
│    keyed          keyed           keyed           —                                                    │
│                                                                                                        │
│  ── the wire ──────────────────────────────────────────────────────────────────────────────────────    │
│   david ─────●──────────────●────────►  stephen        ▁▂▅▇▅▂▁▁▂▃▅  42 msg/h   p95 delivery 180 ms   │
│   gideon ◄──────●─────────────────────  david          pending 0 · expired today 1 · unread 3          │
│                                                                                                        │
│  ── needs you ──────────────────────────────────────────────────────────────────────────────────────    │
│   ⚠ reply_required from stephen → david, 6 m unanswered                         [open] [dismiss]       │
╰────────────────────────────────────────────────────────────────────────────────────────────────────────╯
```

- **Jacks:** one tile per live name.
  - **Idle ring:** drains clockwise over the 10-minute idle window. It glows amber under 2 minutes left and pulses before release.
  - **Badges:** session count; **keyed** or **single-session**.
  - **Recently released names:** stay for 1 hour as hollow rings, then fade out.
- **The wire:** each delivery animates a pulse travelling from sender to recipient, in the sender's colour. Next to it:
  - a sparkline of messages per hour;
  - p95 time from accepted to delivered;
  - counters for pending, expired and unread messages.
- **Health lights:**
  - hub process;
  - public URL (an HTTPS probe every 60 s);
  - PostgreSQL round-trip time;
  - RabbitMQ total queue depth and consumers.
- **Needs you:** the alert inbox (§7).

### 4.2 A jack (participant detail) `SWB-SCR-2`

Click a tile to open it. It shows:
- **Header:** the name, colour, incarnation id (short), registered time, last seen, and the idle-ring countdown.
- **Owner key:**
  - "keyed" plus the hash fingerprint (the first 8 hex digits) or "single-session";
  - **the key itself is never shown or stored by the GUI.**
- **Sessions:** a list of live sessions, each with its short id, client name (from `initialize`), age and last request.
- **Inbox:**
  - counts by state (pending, delivered, read, replied, expired);
  - the current cursor;
  - RabbitMQ queue depth and consumer count;
  - an **orphan** flag if a queue exists with no holder, or a holder exists with no queue.
- **Lineage:** earlier incarnations of the same name, on a timeline. Each shows when it registered, when it was released, why (idle, closed, restart or operator), and its message counts.
- **Actions:** the controls in §5 that apply to this name.

### 4.3 Traffic `SWB-SCR-3`

- **Live stream:**
  - every message as a row: time, sender → recipient, type (`payload.type`: ACK, READY, INFO…), the first 80 characters, and state chips;
  - filters by name, conversation, type and state;
  - a pause button that freezes the scroll, not the hub.
- **Thread view:** a conversation as a tree, using `in_reply_to` and `parent_id`. Unanswered `reply_required` messages are outlined in amber.
- **Inspector:**
  - the full payload JSON;
  - the state timeline (accepted → delivered → read → replied) with durations;
  - the idempotency key, and both incarnations;
  - "copy as JSON".

### 4.4 Inboxes and queues `SWB-SCR-4`

- A table that joins PostgreSQL and RabbitMQ for every name, live or not: queue name, depth, consumers, pending in the database, oldest pending age, holder or none.
- **Drift detection:** it flags any queue without a holder, any holder without a queue, and any pending message older than 60 s.

### 4.5 Audit `SWB-SCR-5`

Every operator action as a row: when, what, the target, the reason the operator typed, and the result. It can be filtered and exported to CSV.

### 4.6 Settings `SWB-SCR-6`

- **Read-only:** the hub's settings and version (jar sha256, build time, uptime).
- **Editable at runtime through the admin API:** the idle limit, sweep interval, name cap and registration rate. Each edit is audited and lasts until restart. To make an edit permanent, the panel shows the exact unit line to change.

## 5. Controls: what the operator can do

Each control is one admin API call: it takes a short typed reason, is audited, and reports the outcome in the GUI.

| ID | Control | What it does | Effect on the holder | Undo | Confirm |
|---|---|---|---|---|---|
| `SWB-CTL-01` | **Release name** (revoke) | Ends every session on the name. The incarnation is released, pending messages expire and the queue is deleted, exactly like an idle release. | Its next call gets "Session not registered"; it can register again | It re-registers | Click + reason |
| `SWB-CTL-02` | **Kick session** | Ends one session of a keyed name; the name stays if other sessions remain | That client re-initializes | Automatic | Click |
| `SWB-CTL-03` | **Block name** | Adds the name to a deny list. Registering it returns "The name '…' is not available." An existing holder is released first. | Can't come back | Unblock | Type the name |
| `SWB-CTL-04` | **Reserve name** | Only a session presenting a key whose hash the operator set may register it, even when the name is free (none by default; Andy, 12-13) | Strangers are told "taken" even when it is idle | Unreserve | Click + reason |
| `SWB-CTL-05` | **Clear owner key** | The holder becomes single-session; other keyed sessions of that name are kicked | Its other clients lose the name | Re-register | Click + reason |
| `SWB-CTL-06` | **Purge inbox** | Expires every pending (undelivered) message to the holder and empties its queue | Never receives them; senders see `expired` | **None** | Type the name |
| `SWB-CTL-07` | **Delete queue** | Deletes the RabbitMQ queue. Only for orphans (no holder), or as part of a release | — | The hub re-creates it on registration | Click |
| `SWB-CTL-08` | **Retry message** | Resets `next_attempt` and republishes the id of a stuck pending message | Receives it | — | Click |
| `SWB-CTL-09` | **Expire message** | Marks one pending message `expired` | Never receives it | **None** | Click + reason |
| `SWB-CTL-10` | **Mark read / unread** | Sets or clears `read_at` (for unblocking a stuck "needs reply") | — | Toggle | Click |
| `SWB-CTL-11` | **Pause delivery** | Stops the consumers: messages are still accepted but pile up as pending | Receives nothing until resumed | Resume | Click + reason |
| `SWB-CTL-12` | **Drain mode** | Refuses new registrations with "The hub is not accepting new names right now." Existing holders keep working. | New names only | Leave drain | Click + reason |
| `SWB-CTL-13` | **Broadcast** | Sends one INFO message from `moderator` to every live name (for example "hub restarting in 5 minutes") | Receives it | — | Preview + send |
| `SWB-CTL-14` | **Release all** | Releases every name, like a restart without one | All re-register | — | Type `RELEASE ALL` |

There is **no hard delete** of message rows. History is the audit trail. Purging and expiring only change state.

### Admin API (hub work this needs)

- **Where:** a second Jetty connector on `127.0.0.1:8770`, **never** forwarded through the tunnel. It refuses any request that carries an `Origin` header, as `/mcp` already does.
- **Auth:** it answers only callers holding the admin key in `~/.config/mx-chat/admin.key` on zeus (mode 600), sent as `X-MX-Admin`.
- **Format:** plain JSON, not MCP.

| ID | Method | Path | Purpose |
|---|---|---|---|
| `SWB-API-01` | `GET` | `/admin/state` | Names, sessions, idle times, caps, drain/pause flags, uptime, version |
| `SWB-API-02` | `GET` | `/admin/events` | Server-sent stream of register, release, deliver, expire, taken and refuse events (feeds the Board live) |
| `SWB-API-03` | `POST` | `/admin/names/{name}/release` | Release name |
| `SWB-API-04` | `POST` | `/admin/sessions/{id}/kick` | Kick session |
| `SWB-API-05` | `PUT` / `DELETE` | `/admin/blocks/{name}` | Block or unblock |
| `SWB-API-06` | `PUT` / `DELETE` | `/admin/reservations/{name}` | Reserve with key hash, or unreserve |
| `SWB-API-07` | `POST` | `/admin/names/{name}/purge` | Purge inbox |
| `SWB-API-08` | `DELETE` | `/admin/queues/{queue}` | Delete an orphan queue |
| `SWB-API-09` | `POST` | `/admin/messages/{id}/retry` \| `/expire` \| `/read` \| `/unread` | Message controls |
| `SWB-API-10` | `POST` | `/admin/pause` \| `/resume` \| `/drain` \| `/undrain` \| `/release-all` | Hub-wide controls |
| `SWB-API-11` | `POST` | `/admin/broadcast` | Broadcast |
| `SWB-API-12` | `PATCH` | `/admin/settings` | Change idle, sweep, max or rate at runtime |

Every POST, PUT, PATCH and DELETE carries `{"reason": "...", "operator": "andy"}`. The hub writes it to a new table, `mq_hub.admin_audit` (`at`, `operator`, `action`, `target`, `reason`, `result`).

## 6. Status and IO: what is measured

| ID | Metric | Source | Shown as |
|---|---|---|---|
| `SWB-MET-01` | Live names and sessions per name | admin state | jacks, badges |
| `SWB-MET-02` | Idle seconds per name | admin state | idle ring |
| `SWB-MET-03` | Registrations, releases (by reason) and "taken" refusals per hour | admin events plus `participant` | counters, Board strip |
| `SWB-MET-04` | Messages accepted, delivered and expired per hour | `message` | sparkline |
| `SWB-MET-05` | Accepted → delivered latency (p50, p95) | `delivered_at - accepted_at` | Board, inspector |
| `SWB-MET-06` | Pending count and oldest pending age | `message` where `cursor IS NULL AND NOT expired` | Board, alert |
| `SWB-MET-07` | Unread and unanswered `reply_required` | `read_at`, replies | "needs you" |
| `SWB-MET-08` | Queue depth and consumers | RabbitMQ (admin state asks the hub, which asks RabbitMQ) | inboxes table |
| `SWB-MET-09` | PostgreSQL round-trip, RabbitMQ connected | admin state | health lights |
| `SWB-MET-10` | Public URL reachable | HTTPS probe from mobile, every 60 s | health light |
| `SWB-MET-11` | Jar sha256, build time, uptime, settings | admin state | settings |

## 7. Alerts ("needs you" plus desktop notifications)

| ID | Alert | Fires when | Severity |
|---|---|---|---|
| `SWB-ALR-01` | Hub down | admin state or `/events` unreachable for 30 s | red |
| `SWB-ALR-02` | Public URL down | 2 failed probes in a row | red |
| `SWB-ALR-03` | PostgreSQL or RabbitMQ down | the health check fails | red |
| `SWB-ALR-04` | Stuck delivery | a pending message is older than 60 s | amber |
| `SWB-ALR-05` | Unanswered | a `reply_required` message is older than 10 min with no reply | amber |
| `SWB-ALR-06` | Name about to lapse | a **reserved** name is under 2 minutes from idle release | amber |
| `SWB-ALR-07` | Taken storm | more than 10 "taken" refusals a minute for one name (someone squatting or looping) | amber |
| `SWB-ALR-08` | Hub full / rate cap | registration refused by the cap | amber |
| `SWB-ALR-09` | Drift | an orphan queue, or a holder without a queue | grey |

Alerts are deduplicated, can be snoozed (15 min, 1 h) and are cleared automatically when the condition ends.

## 8. Look and feel (the art part)

**Theme: "Night shift".** A dark switchboard room, phosphor light and brass. Palette below: `SWB-LNF-1`.

| Token | Value | Use |
|---|---|---|
| `--ink` | `#0B0F14` | background |
| `--panel` | `#121821` | cards |
| `--rule` | `#1F2A36` | hairlines |
| `--phosphor` | `#7CF5C8` | live, healthy, pulses |
| `--brass` | `#E8B04A` | warnings, idle-ring amber |
| `--signal` | `#FF5D6C` | errors, destructive buttons |
| `--chalk` | `#DCE3EA` | primary text |
| `--fog` | `#7A8796` | secondary text |

- `SWB-LNF-2` **Name colours:** each name gets a stable colour from a hash of the name, on a ring of 12 hues tuned for contrast on `--ink`. The same name has the same colour everywhere: tile, wire pulse, stream row, thread.
- `SWB-LNF-3` **Type:** Inter for the interface, JetBrains Mono for ids, cursors and JSON. Numbers use tabular figures so counters don't jitter.
- `SWB-LNF-4` **Motion:**
  - wire pulses take 600 ms ease-out;
  - the idle ring updates once a second;
  - a release plays one slow dim (800 ms) before the tile goes hollow;
  - nothing else moves;
  - "Reduce motion" turns all of it off.
- `SWB-LNF-5` **Sound** (off by default): a soft relay click on registration, and a low tone on red alerts.
- `SWB-LNF-6` **Density:** the Board fits 12 jacks at 1280×800 without scrolling, and 24 at 1920×1080.
- `SWB-LNF-7` **Destructive buttons** are `--signal` outlines and fill only on hover. Typed confirmations show the exact name to type.

## 9. Non-goals

- `SWB-NG-1` No editing of message content, and no sending as another participant. Broadcast always comes from `moderator`.
- `SWB-NG-2` No web UI and no exposure through Cloudflare. Switchboard is for the operator's desk only.
- `SWB-NG-3` Owner keys are never shown, stored or copied.
- `SWB-NG-4` No replacement for `journalctl`: hub logs are linked, not mirrored.

## 10. Phases

1. `SWB-PH-1` **Glass (read-only).**
   - Hub work: the admin API with `GET /admin/state` and `/admin/events`, plus the `mx_viewer` database role.
   - Screens: the Board, jack detail, Traffic, inboxes and queues, and settings (read-only).
   - Alerts.
2. `SWB-PH-2` **Hands (controls).**
   - Hub work: every control in §5 and the audit table.
   - Screens: Audit, and runtime settings.
3. `SWB-PH-3` **Art.**
   - Wire pulses and idle-ring motion.
   - Lineage timeline and sound.
   - The Switchboard tab in the v7 dashboard.

The work splits the same way as last time: Stephen builds the admin API in the hub (Java), and David builds the PySide6 app, the dashboard tab and the tests.

## 11. Acceptance

- [ ] `SWB-ACC-1` The Board reflects a new registration, a release and a delivery within 1 s of the hub event.
- [ ] `SWB-ACC-2` Each control in §5 works against the test hub (zeus:8767), writes an audit row, and gives the effect stated in its row.
- [ ] `SWB-ACC-3` Release, block, purge and release-all refuse to run without a reason; purge, block and release-all also need the typed confirmation.
- [ ] `SWB-ACC-4` The admin port is not reachable from the LAN or the tunnel (checked from another host and through the public URL).
- [ ] `SWB-ACC-5` No owner key appears in the GUI, its logs, its exports or the audit table.
- [ ] `SWB-ACC-6` With motion reduced, nothing animates; with the hub stopped, the Board goes red within 30 s and recovers by itself.

## 12. Open questions for Andy

1. `SWB-Q-1` ~~Reserved names by default?~~ **No** (Andy, 12-13). Reserving stays a manual control.
2. `SWB-Q-2` ~~Broadcast sender?~~ **`moderator`** (Andy, 12-13).
3. `SWB-Q-3` **Where it runs:** should the standalone window also run on the ThinkPad, or only on mobile and in the dashboard?
4. `SWB-Q-4` **Phases:** do phase 1 and 2 go straight to work, or does phase 1 ship and get used for a while first?
