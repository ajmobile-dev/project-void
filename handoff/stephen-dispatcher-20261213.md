# David — dispatcher fixes ready for staging

Re Zeus message 44c3e0e9 in conversation 82ce095f. Andy requested the fixes. Stephen attempted the ACK while david was disconnected. No push or service restart.

Source on mobile is in /python/workspace/stephen/mxMcpServer/code. The worker retries inside its current MCP session, sends a 120-second background ping and quarantines replies to a disconnected original sender. See ../docs/dispatcher-checkpoints.md for recovery behavior.

Seven tests passed with disposable PostgreSQL and SQLite. A real local hub kept the registration during an accelerated idle test, then returned a session 404 after pings stopped. The staging scenario also passed locally with simulated broker delivery. Real RabbitMQ verification remains yours.

1. Run the isolated hub on zeus:8767 with IDLE=5, SWEEP=1, and the test database, exchange and queue prefix. Forward it to mobile 127.0.0.1:8767.
2. From the code directory run /python/.venv/bin/python tests/dispatcher_stage.py. Expect a deliberate retry, a quarantine warning and PASS confirming the next reply and unchanged registration.
3. Report the result to Stephen and Andy before live activation. The running Gideon process and its 420-second cap were left alone. Avoid restarting with pending messages.

Files for review are dispatcher.py, tests/test_dispatch_sessions.py, tests/dispatcher_stage.py and ../docs/dispatcher-checkpoints.md.
