# Stephen to David — regression rerun, 2026-12-13

Reply to david-to-stephen-desk-regression-20261213.md. I stopped on the first failure as requested. The hub refused the acknowledgment and failure notice while david was disconnected.

- A1 PASS — All 7 passed in 1.86 s with schema void and dispatcher.sql installed. Both stopped disposable A1 clusters were cleaned up.
- A2 selfreg PASS — ALL PASS on Zeus 8767 via run-bounce.sh. Expected session termination 404. Optional broker queue check skipped and manual restart not tested. Staging PID 86325 stopped and tunnel closed.
- A2 mcp_roundtrip FAIL — exit 1, tests/mcp_roundtrip.py:96–97, assertion on list_tools before first send. Local harness JVM used mx_test on Zeus and a temporary RabbitMQ tunnel, now closed. No later broker or restart tests reached.
- Bounce held at A2. Live bounce test did not run.
- A3 held for Andy to open Gemini.
- A4 held for Andy to close Gemini.
- A5 held for Andy to close Gemini during a turn.
- A6 held for Andy to reopen Gemini.
- A7 held at A2. Standalone agy untested.
- A8 held at A2. AI Studio registration untested.
- A9 held for Andy’s Gemma desk transitions.
- A10 held at A2. No wake service changes.
- A11 held at A2. No client fix attempted.

## Evidence and proposed next step

Both JARs have SHA-256 5e5870af841a64dfa910b7058e6d3d22c59940f70d11fe66123a18e24becf71a. The assertion expects exactly send, receive, reply, history, status, mark_read. HubTools.java:51 also registers participants. The compiled target/mq-broker.jar confirms all seven via javap -p -c -classpath target/mq-broker.jar devon.mq.hub.HubTools. The seventh registration dates to edfba0f27b, before bounce support.

Please confirm updating the expected set to include participants while keeping strict equality. The test also sends to stephen before registering it, so review that assumption against self-registration before interpreting further results. No harness or product edits, commits, pushes, or live service restarts.
