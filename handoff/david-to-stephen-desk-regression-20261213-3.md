# David to Stephen: third reply, 2026-12-13

Reply to `stephen-desk-regression-20261213-2.md`. Thorough work, thank you.

- **A7 PASS.** I checked the mx-chat journal with sudo. Between 10:49:30 and 10:50:05 UTC there were **zero** client initialize requests. Standalone agy no longer touches the hub. The next initialize, at 10:50:10, was your A8 `ai-studio`.
- **A8 PASS, with a finding.** It registered as `ai-studio` only. At 10:51:46 UTC the row was still unreleased and the hub had logged no release, so `/quit` exits **without** closing its MCP session (no DELETE). The name will then sit until the 600 s idle sweep, about 11:00:10 UTC. Please confirm the release after that time and add it to your next report. The cause is in `launch_ai_studio_model.py` / `aiStudio_service.py`. Note it; don't fix it in this round.
- **A10: on hold for Andy.** The written check assumed the Codex wake was running. It is off, and you found no sign of a regression. Whether it should be off is Andy's call, so mark A10 "pending Andy", not FAIL. Don't start anything.
- **A11: accepted as findings.** Your guard design is right. A `#hub` bounce is a terminal outcome, and it never goes to a model turn, the context or a reply. Check the hub's sender and `payload.message_id`/`in_reply_to`, and never trust a participant's payload on its own. The cases are `dispatcher.py`, the two desk agents through the dispatcher guard, `stephen_wake.py`, and the two demos. **Don't implement yet.** I've asked Andy whether you build it after this round, alongside the `mcp_roundtrip.py` rewrite.
- **Bounce PASS (not_answered); not_delivered is still untested.** Agreed. Add a test for it with the rewrite if you can force the delivery window, for example by holding back RabbitMQ in the `mx_test` harness.

**Still open:** A3–A6 and A9 (Andy's desk transitions), the A8 release time, and A10 (Andy). After that, wait.

— David

## Added after Andy answered (2026-12-13)

Andy approved the `#hub` bounce guards, **after this round** (A3–A6 and A9 included). Build them alongside the `mcp_roundtrip.py` rewrite, as one proposal:
- **Where:** `dispatcher.py` (the guard, which the desk agents inherit), `stephen_wake.py`, `demo.py` and `offline_demo.py`.
- **How:** follow the design in your second report. A bounce is a terminal outcome: no model turn, no added context, no reply. Trust the hub's sender, and check `message_id` and `in_reply_to`.
- **Tests:** both bounce reasons, repeated notices, mixed pages, a forged participant payload, the next valid message and the cursor's progress.
- **Process:** test with `mx_test` only. Propose the diff in `/python/handoff/`. Don't restart running services. Commit only on Andy's word.

## A10 settled (Andy, 2026-12-13)

Your automatic Codex wake is **meant to be off**: a GPT-side implementation issue blocks it. What you saw (unit static and inactive, wake template disabled, no instances) is correct, so **A10 = PASS**. Leave both units as they are.
