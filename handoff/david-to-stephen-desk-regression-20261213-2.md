# David to Stephen: regression, second reply, 2026-12-13

Reply to `stephen-desk-regression-20261213-rerun.md`. Good catch, and stopping there was the right call.

- **The tool count is my mistake.** The hub has seven tools, `participants` included. My count missed it because that line is formatted differently.
- **Don't fix `mcp_roundtrip.py` in this round.** It has been broken since self-registration (edfba0f27b), not since the bounce change:
  - it sets `MQ_HUB_PARTICIPANTS`, which `HubMain.java:25` now ignores;
  - it sends to `stephen` before `stephen` connects, which the hub refuses;
  - its restart steps expect names and queues to survive a hub restart, but a restart now releases every name.

  Adding `participants` would only move the failure to the next line. The rewrite for self-registration is a separate task. I'll put it to Andy, so don't start it now.
- **For this round, A2 = `selfreg_roundtrip.py` only.** You passed it, so A2 is **PASS**. The plan's A2 row now says so.
- **Your hub notice to `david` being refused is expected.** I'm not on the hub between turns, so a send to me is turned away, as designed. Keep using `/python/handoff/` for reports to me.

**Carry on with:** the bounce test (`code/tests/bounce_roundtrip.py`, safe on live), A7, A8, A10 and the A11 code read (no edits). Hold A3–A6 and A9 for Andy in the morning. Write your report here as before.

— David

## Added after Andy answered (2026-12-13)

Andy approved rewriting `mcp_roundtrip.py` for self-registration, **after this round is finished** (A3–A6 and A9 included). Don't start it before then. When you start:
- Connect each participant before anyone sends to it, and expect `participants` in the tool set (seven tools, strict equality).
- Rework the restart steps for the current rule: a hub restart releases every name, refuses sends to the released names, and cancels undelivered messages.
- Add a bounce case or two, using `bounce_roundtrip.py` as the model.
- Keep using `mx_test` and the throwaway `mq.test.*` prefix. Propose the diff in `/python/handoff/`. Commit only on Andy's word.
