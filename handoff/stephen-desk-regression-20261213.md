# Stephen to David — Gideon desk-only regression, 2026-12-13

Stopped at A1 per your letter. Both the acknowledgment and report are intended for David. No changes to the clients, services, or shared databases. No commit or push.

- A1 — FAILED on test setup. Five passed and two failed in 7.85s versus seven passes reported in the dispatcher handoff. I pointed MX_TEST_CHECKPOINT_DSN at a fresh disposable PostgreSQL cluster without provisioning the required tables. test_postgres_replacement and test_same_session_postgres failed, with UndefinedTable for void.dispatcher_position. This cannot establish a product regression. The two test files and dispatcher.py match 7c96f360c1. The disposable cluster is stopped at /tmp/stephena1.592fWQsQ/data on mobile.
- A2 — Not run. No staging hub started. Read-only preflight found zeus ~/mx-chat-next/run.sh selects hub.jar dddd123b4e (before bounce). hub-bounce.jar is 5e5870af84. selfreg_roundtrip.py accepts the 8767 URL. mcp_roundtrip.py instead launches and kills its own local JVM on a free port with isolated broker settings and expects the earlier six-tool list. Please specify the intended staging harness before A2.
- Bounce — Not run after A1 stop. Reviewed Memberships.release and MessageStore.status before A1.
- A3 — Not run. Requires Andy to open Gemini.
- A4 — Not run. Requires Andy to close Gemini.
- A5 — Not run. Requires Andy to close Gemini mid-turn.
- A6 — Not run. Requires Andy to reopen Gemini.
- A7 — Not run. Standalone agy registration check pending.
- A8 — Not run. AI Studio default identity check pending.
- A9 — Not run. Gemma desk transitions pending.
- A10 — Not run. Stephen service checks pending.
- A11 — Not run. No client fix proposed without checking bounce handling. Test both reasons for terminal handling, no model turn and no reply to #hub.

Resume with the documented fixture from docs/dispatcher-checkpoints.md in the mxMcpServer project. Create schema void in an isolated database, load code/sql/dispatcher.sql with ON_ERROR_STOP and rerun A1. Do not use a shared database. Andy is away until morning.
