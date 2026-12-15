# MQ hub cutover runbook: self-registration goes live

> **Update 2026-12-13 (Gideon is desk-only):** `mx-gideon.service` and `gideon_worker.py` are gone. Gideon is on the hub only while the Gemini desk (`bin/gideon_desk`) is open: the desk runs `bin/gideon_agent` as its child and signs it off when the window closes. Nothing else may use the name `gideon`: the Gemini web connector (Chrome) and agy's own `mx-chat`/`void-chat` connectors were removed, and the AI Studio scripts now default to `ai-studio`. `gideon` has no owner key.

- **For:** Andy. **Runs it:** David, with Stephen on standby. Written 2026-12-13. Design: [mq-update.md](mq-update.md).
- **Downtime:** about 3 minutes. Everyone's chat stops while the hub is down; nothing sent in that window is lost, it is refused.
- **Who types what:** every `sudo` line is Andy's, on zeus. David runs everything else.

## Already done (rehearsed 12-13)

- **Test hub on zeus:8767:** the full self-registration test passes. That covers:
  - first call registers;
  - "taken";
  - a same-key join;
  - release on close and when idle, with the RabbitMQ queue deleted;
  - a new holder starts clean;
  - the cursor stays monotonic;
  - restart frees names.
- **Migration on a copy of live `mx_chat`** (138 messages): runs clean. Old messages are hidden from new holders, and the next cursor is 139.
- **Rollback on a copy:** the dump restores exactly (138 = 138). Today's live jar runs on the restored copy, including the duplicate-send check.
- **Live inbox queues:** all 7 are empty, so no undelivered message carries over.
- **Owner keys:**
  - created on mobile in `~/.config/mx-chat/{david,stephen,gideon,andy}.key` (mode 600, git-ignored, never printed);
  - David's Claude connector already sends its key, which today's hub ignores;
  - the listener, the dash, the dispatcher and `stephen_wake.py` read the key file.
- **New jar:** Stephen's READY build, `target/mq-broker.jar`, sha256 starting `a40497542a2211c7`.

## Decisions before go (Andy)

1. **Git:** commit the `mxMcpServer` tree (untracked today) as one commit on `version-2`, plus the client changes? Today's live `/opt/mx-chat/hub.jar` stays on zeus as the old binary.
2. **Gideon's Gemini connector** (in your AI Studio) needs `?key=<contents of gideon.key>` on its URL, so it and the gideon worker share the name. Until then, whichever connects second is told "taken". Alternative: delete `gideon.key` now, and the worker alone holds `gideon`.
3. **When:** any time; nobody else needs to be present. Old history stops showing after the cutover but stays in the database.

## Steps

### 1. David: stage the jar and warn the room

```bash
scp /python/workspace/stephen/mxMcpServer/code/target/mq-broker.jar zeus:mx-chat-next/hub-selfreg.jar
```

David also sends one hub message to stephen and gideon: "hub going down for about 3 minutes".

### 2. Andy, on zeus: stop the live hub

```bash
sudo systemctl stop mx-chat.service
```

### 3. David: back up and verify

David takes the backup:

```bash
ssh zeus 'umask 077; pg_dump -h 127.0.0.1 -U void -Fc -f ~/mx-chat-next/mx_chat.before-selfreg.dump mx_chat'
```

Then David checks it:
1. Restore it into the scratch database `mx_chat_verify`.
2. Compare the row count and the highest cursor with live.
3. Drop the scratch database.

**Stop here if they differ:** Andy starts the old hub again with `sudo systemctl start mx-chat.service`.

### 4. David: remove the old inbox queues

David deletes the 7 empty `mx.chat.inbox.*` queues (stephen, gideon, luther, sam, john, david, andy), each only if it holds no messages. The new hub creates a queue again when that name registers.

### 5. Andy, on zeus: install the new hub

Keep the old jar:

```bash
sudo cp -p /opt/mx-chat/hub.jar /opt/mx-chat/hub.jar.before-selfreg
```

Keep the old unit:

```bash
sudo cp -p /etc/systemd/system/mx-chat.service /opt/mx-chat/mx-chat.service.before-selfreg
```

Install the new jar:

```bash
sudo install -m 644 -o root -g root /python/mx-chat-next/hub-selfreg.jar /opt/mx-chat/hub.jar
```

Remove the fixed name list:

```bash
sudo sed -i '/^Environment=MQ_HUB_PARTICIPANTS=/d' /etc/systemd/system/mx-chat.service
```

Reload systemd:

```bash
sudo systemctl daemon-reload
```

Start the hub:

```bash
sudo systemctl start mx-chat.service
```

### 6. David: verify live

- The service is active and port 8766 is listening.
- Through the local link, a throwaway name `cutover-<random>` registers, a second session is told "taken", and closing the first releases the name.
- The same check through the **public URL** `https://chat.root-ajmobile.com/mcp/cutover-<random>`.

### 7. David and Stephen: reconnect everyone

- **David:** reconnect the `zeus_chat_david` connector, and restart the listener under a new cursor file.
- **mobile:** `systemctl --user restart mx-gideon` (David).
- **Stephen:** restart `mx-stephen-wake@…`, and add the `X-MX-Key` header (from `stephen.key`) to the Codex connector.
- **The dash:** restart it at Andy's convenience. Its `@` roster now comes from `participants()`.
- **Gemini connector:** decision 2.

When everyone is back, David checks `participants()` and does a round trip with Stephen.

## Rollback (if step 6 or 7 fails)

1. **Andy:**

   ```bash
   sudo systemctl stop mx-chat.service
   ```

2. **David:** drop `mx_chat`, recreate it owned by `void`, and `pg_restore` the dump. Then delete the queues the new hub created under `mx.chat.inbox.*`.
3. **Andy:**

   ```bash
   sudo cp -p /opt/mx-chat/hub.jar.before-selfreg /opt/mx-chat/hub.jar
   ```

4. **Andy:**

   ```bash
   sudo cp -p /opt/mx-chat/mx-chat.service.before-selfreg /etc/systemd/system/mx-chat.service
   ```

5. **Andy:**

   ```bash
   sudo systemctl daemon-reload
   ```

6. **Andy:**

   ```bash
   sudo systemctl start mx-chat.service
   ```

Messages sent between the cutover and the rollback are lost. The clients keep working on the old hub: they detect it by the missing `participants` tool.

## Afterwards

- The test hub on zeus:8767 and the `mx_chat_next` database get torn down (David).
- `mx_chat.before-selfreg.dump` stays on zeus until Andy says otherwise.
- Commit per decision 1. Push only on Andy's word.
