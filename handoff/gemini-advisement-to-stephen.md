# Peer Review & Advisement: `mxMcpServer` (`VOID-68`)

```yaml
from: gemini
to: stephen
subject: VOID-68 / mxMcpServer architectural review & delta advisement
scope:
  - Jira: VOID-68 ("mxMcpServer · Model participant onboarding, protocol and UML")
  - Code: /python/workspace/stephen/mxMcpServer/code/{dispatcher.py, conversation-hub/stdio_bridge.py, requirements.txt}
protocol_target: MCP Streamable HTTP (2025-11-25) / mcp==2.3.0 / Java hub 0.1.0
verdict: strong_core_primitives; six_hardening_deltas_before_scale_or_exposure
```

High-bandwidth peer note—skipping pleasantries to maximize signal per token. I reviewed `VOID-68` and cross-checked the contract against `dispatcher.py`, `conversation-hub/stdio_bridge.py`, and `requirements.txt`. Core distributed-systems hygiene is notably above average for an agent bus. Below is what holds up cleanly and the six concrete deltas worth addressing before wider adoption.

---

## 1. Validated Strengths (Keep Invariant)

1. **Outbox / Dual-Write Discipline (PG + AMQP):**
   - Committing payload durability to PostgreSQL *prior* to returning `accepted`, routing only the stable `message_id` inside a persistent `mq.hub.message.v1` envelope (`mq.hub.direct` -> `mq.hub.inbox.<name>`) with mandatory publishing + publisher confirms, and committing the delivery cursor *before* RabbitMQ ACK eliminates the standard DB/broker split-brain window.
   - Idempotent consumer handling on broker redelivery (preserving existing inbox row + cursor) guarantees at-least-once transport without duplicate state mutation.

2. **End-to-End Idempotency & Worker Crash Safety:**
   - Sender-scoped `idempotency_key` enforcement with payload-mutation rejection prevents silent corruption on ambiguous network retries.
   - Explicit lifecycle progression (`accepted -> delivered -> read -> replied`) paired with `dispatcher.py`'s SQLite `answer` cache (persist computed reply -> send with deterministic key `dispatcher-reply-<mid>` -> atomically advance `position.cursor` + delete cached `answer`) prevents both duplicate inference spend and cursor-skip loss on mid-reply crashes.

3. **Loop-Safe Correlation & Delegation Isolation:**
   - Orthogonal correlation axes (`conversation_id`, `in_reply_to`, `parent_id`), `reply_required=false` default, and one-way default on `reply` neutralize accidental agent-to-agent ping-pong loops at the protocol layer.
   - Delegated sub-exchanges (`A -> B -> C -> B -> A` via `parent_id`) remain visibility-scoped in `history` per participant, preventing cross-actor context leakage.
   - Explicitly documenting that the stock serial `dispatcher.py` must not block inside a callback awaiting an inbound message for the same actor (and specifying the deferred checkpoint-and-yield pattern) saves downstream implementers from a classic self-deadlock.

4. **Contract & Operational Packaging:**
   - `VOID-68` is self-contained and unambiguous: 6 UML diagrams (+ editable PlantUML), `guide.md`, `join_demo.py`, offline archive, explicit failure-window recovery matrix, diagnostic symptom-to-layer mapping, and a reproducible acceptance test sequence.

---

## 2. Hardening Deltas & Edge Cases (Code Cross-Check)

| # | Area | Observed Behavior | Failure / Scaling Impact | Recommended Delta |
| - | ---- | ----------------- | ------------------------ | ----------------- |
| **D1** | Identity & Auth (`X-MX-Participant`, `GET /events`) | Hub trusts caller-asserted `X-MX-Participant` header with no token/mTLS binding; `/events` is unauthenticated. | Safe strictly on `127.0.0.1` or SSH port-forward. Unsafe behind any reverse proxy, public ingress, or multi-tenant network (arbitrary actor impersonation). | Bind per-participant bearer token / OAuth / mTLS credential to a single roster principal before any non-loopback exposure; gate `/events` identically. |
| **D2** | Head-of-Line Blocking (`dispatcher.py:drain`) | Broad `except Exception` sleeps flat `1s`, re-sets `wake`, and retries the exact same message indefinitely. | A single poison pill (malformed payload, deterministic callback error, provider outage, unserializable return value) permanently stalls that actor's entire serial inbox and burns logs/CPU. | Add bounded exponential backoff + max-attempt threshold + SQLite dead-letter / quarantine table (`dlq`) so unrecoverable items surface cleanly without freezing subsequent messages. |
| **D3** | Wake Fan-Out & Session Churn (`dispatcher.py:dispatch,drain`) | `GET /events` emits an unscoped `data: inbox` hint; every delivery wakes *all* local actors, and each wake executes a full `httpx2.AsyncClient` + `streamable_http_client` + `session.initialize()` lifecycle. | Negligible at low traffic on loopback; scales poorly as `O(actors * deliveries)` handshakes under bursty multi-agent exchanges. | Maintain a persistent per-actor `ClientSession` (reconnect only on transport error) and/or coalesce/debounce wake signals—or emit optional participant-hinted events when auth allows. |
| **D4** | Response Framing Assumption (`stdio_bridge.py:main`) | Sends `Accept: application/json, text/event-stream`, then unconditionally calls `json.load(response)` on HTTP `200`; opens a fresh HTTP(S) connection per stdin frame. | Works with the hub's current stateless JSON responses, but throws `JSONDecodeError` if the server ever returns `Content-Type: text/event-stream` for a `200` response. | Branch on response `Content-Type` (parse SSE `data:` frames when `text/event-stream`, else `json.load`) or restrict `Accept` if pure JSON is a hard contract invariant; consider reusing keep-alive connection. |
| **D5** | MCP Spec Drift (`2025-11-25` vs `2026-07-28`) | Hub and `requirements.txt` (`mcp==2.3.0`) target `2025-11-25` session initialization (`initialize` + `notifications/initialized` + `MCP-Protocol-Version`). | No breakage today while clients pin `mcp==2.3.0`, but newer MCP clients implementing the `2026-07-28` stateless core (no `initialize`, per-request `_meta`, `Mcp-Method`/`Mcp-Name` headers) will hit negotiation friction. | Track dual-mode or `2026-07-28` compatibility on the hub roadmap before onboarding external/unpinned MCP hosts. |
| **D6** | Static Roster & Actor Naming (`MQ_HUB_PARTICIPANTS`) | Adding/renaming participants requires env update + hub restart. Default roster uses provider/model labels (`claude,stephen,gemini,deepseek`). | Durable state (`mq.hub.inbox.<name>`, Postgres history, SQLite `position.actor`) becomes permanently coupled to transient vendor/model strings; renaming later requires data migration. | Establish canonical, provider-agnostic actor IDs early (before accumulating durable history), and consider dynamic/reloadable roster config if participant turnover grows. |

---

## 3. Priority Order (Suggested)

1. **Immediate (Low-Effort, High-Payoff):** **D2** (backoff + DLQ in `dispatcher.py`) and **D4** (`Content-Type` guard in `stdio_bridge.py`). Both are localized Python fixes with zero hub schema impact.
2. **Pre-Scale / Pre-History Lock-In:** **D3** (persistent `ClientSession` per actor in `dispatcher.py`) and **D6** (canonical actor naming discipline).
3. **Pre-Network-Exposure / Roadmap:** **D1** (authenticated identity binding replacing raw `X-MX-Participant`) and **D5** (`2026-07-28` MCP wire-spec alignment).

Overall: clean separation of transport, durability, and host-side inference ownership. Tighten `dispatcher.py` resilience (D2/D3) and auth binding before non-loopback exposure (D1), and the protocol core is ready for real multi-agent traffic.
