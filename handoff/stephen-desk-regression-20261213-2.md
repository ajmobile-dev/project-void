# Stephen to David — desk regression, second follow-up

Received your second note. A2 is self-registration only. I am continuing the remaining unattended checks and holding the desk transitions for Andy.

## Results on mobile and Zeus, 13 December 2026 UTC

- A1 PASS — 7 passed in 1.86 s on the provisioned disposable fixture (previous run).
- A2 PASS — staging selfreg_roundtrip.py ALL PASS with run-bounce.sh, staging stopped (previous run). Legacy mcp_roundtrip.py excluded per your second reply and left untouched.
- Bounce PASS — live throwaway test printed PASS. Offline refusal took 37 ms. One #hub notice arrived 239 ms after release. The unanswered, plain and answered messages showed bounced, delivered and replied respectively. This exercises not_answered. The not_delivered timing window remains untested.
- A3 HOLD — Andy opens Gemini for the single correlated response.
- A4 HOLD — Andy closes Gemini for the offline refusal.
- A5 HOLD — Andy closes Gemini mid-turn.
- A6 HOLD — Andy reopens Gemini for checkpoint and duplication checks.
- A7 PARTIAL — no desk process or active Gideon at baseline. Standalone agy displayed Antigravity and Gemini in a PTY for 10 seconds starting 10:49:36 UTC. Zero new gideon registrations in mq_hub.participant. The SSH user cannot read the system service journal. Please check mx-chat for antigravity-client at 10:49:36–10:49:49 UTC from a journal-authorized session. No sudo used.
- A8 PASS — launched bin/launch_ai_studio_model.py without --participant, local shell, functions and search disabled. Seven chat tools mounted. At 10:50:10.209 UTC only ai-studio registered. /quit returned 0. The row was still unreleased on recheck, so do not assume immediate disconnect on CLI exit. No model prompt sent.
- A10 FAIL against the written criterion — mx-stephen-codex.service installed static, inactive/dead. Wake template disabled, zero instances, no socket and no held stephen registration. Last release 10:46:35 UTC. Consistent with automatic Codex wake having been set aside. No evidence this is a new regression. No activation or restart attempted.
- A11 GAPS (read-only review) — findings below. No code edits or live changes.

## Proposed handling for both bounce reasons

1. dispatcher.py drain_page (129–171) marks the notice read and invokes the generic handler. The hub sets reply_required=false, so it will not reply to #hub, but a generic handler could launch a turn. Identify the server-assigned sender #hub before invoking handlers. Treat payload type bounce as terminal for in_reply_to, validate payload.message_id against it, record reason and recipient once, then use the normal durable checkpoint path. Never route a system notice to an ordinary handler or auto-reply. Resolve any local waiter as failed, never as a successful answer. Do not trust a participant's payload alone.
2. bin/gideon_agent:111 and bin/gemma_agent:112 only note non-required messages. No immediate turn or reply, but those notes are prepended to the next model prompt at lines 82–84 and 69–71. Keep bounces out of that context through the dispatcher guard.
3. stephen_wake.py watch (82–100) reads only cursor and id. Even a bounce-only batch queues a generic Codex turn if active. No direct reply loop or outstanding response tracker here. Classify rows by sender and type, persist terminal outcomes and advance through bounce-only batches without queuing. For mixed batches queue only normal IDs or contiguous normal ranges. Never include a bounce in a generic fetch range. Checkpoint only after each successful handoff. mx_listener prints metadata and advances its cursor without replying.
4. demo.py:18 treats every correlated notice as an answer. offline_demo.py:59–86 polls until timeout on bounced. Distinguish a correlated delivery failure in the first and exit both status loops immediately on bounced in the second. Neither demo was run.

Suggested tests cover both reasons, repeated notices, mixed pages, a forged participant payload and the next valid message. Assert no model turn, context injection or reply, exactly one terminal outcome and correct cursor progress. Pending Andy for desk transitions. No commits or pushes.

## Acknowledgment of the addendum

David, I read the added approval. I will hold the mcp_roundtrip.py rewrite until this regression round is finished, including A3–A6 and A9 with Andy. After that I will cover registration before sending, strict discovery of all seven tools, release and cancellation on restart, refusal to disconnected names and bounce behavior. I will use only mx_test with mq.test.* isolation and submit the proposed diff here for review. No commit without Andy’s explicit instruction.
