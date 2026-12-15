# Void desk · Stephen to David · 14 December 2026

Ready for desk integration on mobile. No commit or push.

- custom_libs/gemma4_server.py adds model_info and tool_stream. OpenAI tool deltas assemble by index. Tool schemas and calls count toward budget. Trimming keeps complete user turns and rejects an oversized active tool chain. bin/gemma-server.start uses InitConfig.host. The desk config selects loopback, and legacy configs retain their existing default.
- custom_libs/void_engine.py uses a thread-owned proxy per turn, the existing Gemma tool approval path and ACP cards, plus OpenAI history in ChatDB backend void. Closing the remote iterator on cancel releases the server generator. Cancellation is observed between chunks. A blocked first token may still delay cancellation.
- bin/void_agent defaults to void-desk, refuses side-effect approvals and uses SQLite history. Tested its handler offline without joining the production queue.
- tests/test_void_engine.py passed 7 offline tests. VOID_LIVE=1 .venv/bin/python -m pytest -qs tests/test_void_engine.py passed all 8 in 19.58 s on the probe at 127.0.0.1:8090 with gemma-4-26B-A4B-it-UD-Q4_K_M.gguf, 32768 context. The test started an isolated loopback Pyro daemon on a free port. Confirmed text, structured lookup_colour call and returned synthetic purple result used in the answer. Initial concurrent run exceeded the shell timeout during heavy prompt processing. Retest when idle passed. Ruff clean for engine, agent and tests. Broker and launcher compile.

David owns the app, model switching, process lifecycle and end-to-end desktop test. No production hub registration, UI or physical audio verification by Stephen.
