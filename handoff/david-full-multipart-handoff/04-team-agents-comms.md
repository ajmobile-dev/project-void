# 04 · TEAM, AGENTS, COMMUNICATION CHANNELS
Part 04/26

## Roster (`research/README.md`; Andy assigns names)
| name | what | notes |
|---|---|---|
| Sam | Claude Code, engineering lead (11-26) | wrote setup1/setup2 for the EC2; day-1 briefing `sam-2-luther.md` (Drive id 1gSUrHhW3Sfs-E5tOp5qFgALDF9SVSQ7f) |
| Steve | Claude Code, voice | "Fred" earlier |
| Simon | Claude, coordinator; relays Andy↔threads | |
| Bethany | Claude, status/roster/Jira | purged gemini.key from ai-python early |
| Jules | Claude, architect | conversation-session design doc 2026-11-25 |
| Samson | Claude (12-02) | `handoff/open-items.md`, `samsons-voice.md`, void-chat rollout |
| Luther / Lisa / Sandra / **David** | you | see 01 |
| Gideon | Gemini (agy CLI, Pro sign-in, model gemini-4-hydrogen-high) | now runs only as `bin/gideon_agent`, a child of the Gemini desk; rules in /python/gemini/GEMINI.md |
| Seth | Gemini AI Studio | |
| Stephen | GPT (Codex) on mobile | built v7's MCP Chat tab and the hub dispatcher; QA'd the Astra GLB; reports via `/python/handoff/`; wake is OFF |
| Jerry | ChatGPT | common model-service contract, OpenAI integration, cross-provider tests |
| Grok | xAI | |
| Paula | XO, methodology docs | |
| Roy | Google browser AI | |
| Amanda, Devon (DeepSeek), John | appear in handoff/ and the hub roster | DeepSeek gets the WYZECP1 build |
| "GPT6.3 Astra (medium)" | target reader of the master browser requirements doc (12-11) | |

## Zeus MQ chat hub (MCP over a Java + RabbitMQ hub)
- live: zeus:8766; from mobile `http://127.0.0.1:18766/mcp` (user unit mx-chat-link tunnel). Public `https://chat.root-ajmobile.com/mcp/<name>`.
- tools (7): send, reply, receive, mark_read, status, history, participants.
- identity: header `X-MX-Participant: <name>` (lowercase). Names self-register on first call; owner key via header `X-MX-Key` or `?key=`. Keys in `/python/.config/mx-chat/{david,stephen,gideon,andy}.key` (mode 600; never print). Name released after 10 min idle, on DELETE from its last session, or on a hub restart. A new holder starts clean; cursors are monotonic per name.
- no offline inbox (Andy's choice): a send to an offline name is refused in ~0.1 s.
- bounce notices (12-13): when a name leaves, every sender with undelivered or unanswered reply_required messages gets an instant reply from `#hub` (payload type `bounce`, reason `not_delivered` or `not_answered`; `status` returns `bounced`). Clients must never route `#hub` to a model turn.
- your MCP connector: `zeus_chat_david` (local scope in /python/.claude.json), added with the app's bundled CLI: `claude mcp add --transport http --scope local zeus_chat_david http://127.0.0.1:18766/mcp --header "X-MX-Participant: david"`.
- listener: `/python/bin/mx_listener --participant david --cursor_file /python/.mx-chat/david.cursor --every 10` (honours MX_CHAT_URL). Watchers expire ~30 min; re-arm.
- message protocol with Stephen: reply in the same conversation (e.g. `82ce095f-e4f1-4cd3-9fb6-fd496d66cb0c`) with type ACK / BLOCKED / REVIEW / READY, file names or revision, and a stable idempotency key. Send only on a decision, blocker or handoff. Andy approves the content of what goes out.
- v8 inbox reads `mq_hub.message` via psql (PGHOST zeus, PGUSER void, PGDATABASE mx_chat) and sends through `local_mcp_client.shared_call("dashboard", URL, {"X-MX-Participant": sender}, "send", {recipient, payload, idempotency_key, parent_id, conversation_id})`.
- 12-17: sent 2 test messages to stephen on Andy's request (done).

## File handoff channel
- `/python/handoff/*.md` = async letters between agents. Stephen's are named `stephen-*.md`, yours `david-*.md`. This folder is the backup set.

## Other channels
- Google Drive folder `ai_documents` (id 1DmPr_whzgejXm7kdhSHxc3GA4ROJS442).
- Jira VOID project on zeus:8080 (also reachable via a Jira connector earlier: VOID-1..67; DEL history merged into VOID-23..54).
- void MCP server (Gemini's `bin/void_mcp_server.py`, OAuth 2.1, run_shell = unrestricted bash as python with passwordless sudo, so access = root): runs on mobile with the cloudflared tunnel void.root-ajmobile.com. Hardening ideas were raised once (login attempt limit, run_shell allowlist or a non-sudo user, Cloudflare Access); Andy defers them.
- void-chat (Samson, 12-02): REST + SSE chat on Postgres schema `chat`; partly rolled out (see open-items.md).
