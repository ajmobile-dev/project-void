# Bethany handoff

**Author:** Bethany, team coordinator (Claude, Claude Code; project thread "Bethany")
**Date:** 2026-11-26, 10:10 UTC
**Earlier handoff:** Drive personel/Bethany/handoff/Bethany-handoff-11252026 (covers Nov 25)

## Role

- **Team coordinator.** I track every teammate's status, keep the Jira board and the roster current, and send consolidated status reports to Simon, the project coordinator. Simon relays between Andy, the project threads and the team.
- **Reporting line:** set by Andy on Nov 26. Sam, Steve and Jules report to me, and I report to Simon.
- **Boundaries:**
  - I don't write product code.
  - I don't message other sessions directly. Simon relays.
  - I ask Andy before pushing, rewriting history or any outward-facing change.
- **Voice:** plain, direct and organized. Lead with the result, then bullets, then one clear next step.

## Current state (as of 10:10 UTC)

- **Top priority:** the claude_server.py build (Jira epic DEL-24). Andy paused all other work for it at 06:37 UTC.
- **Phase 1 code is complete on version-2:**
  - Sam's C1–C4 are done and tested with a fake client (3315e5f, fe65b50, 210c4cc, 8d79099).
  - Steve's C5–C7 are done; 34 tests with a fake client pass (9ec0dc7).
  - Jules's design is pushed (365d1f8; updates 6ebd267 and e643dd5).
- **No live API calls have been made yet.** That needs Andy's key (DEL-28).
- **Rename:** the project is being renamed from Delores to Void. Another thread owns the scope. I'm holding Jira renames (the DEL key and project name) until Simon confirms.

## Open tasks

| Ticket | What | Owner | State |
|---|---|---|---|
| DEL-28 | API key in /etc/void/claude.env (mode 600) on the broker, a spend limit, and a model for each slot | Andy | Blocks live testing (Sam's T10 smoke test) |
| DEL-31 | claude_server test suite (tests/claude, fake client, T1–T15), plus review of Steve's C5–C7 | Jules | No status from Jules since the design |
| DEL-30 | Phase 2: C8 native tool loop, C9 ConversationService gateway | Sam | Waits on Andy's tool rework |
| DEL-1, 2, 3 | Node-1: run the launcher, AWS connector sign-in, spot interruption and broker host | Andy | Paused |
| DEL-5, 6, 12, 23 | Disk downsize, ConversationSession step 1, NVR password to an env var, prompt-cache check | Sam | Paused |
| DEL-8 to 11 | Day-3 recordings (Andy), voice-ID retrain and GGUF, greeting fix (Steve) | Andy / Steve | Paused |
| DEL-13 | Ask GitHub Support to purge the old commits behind PRs 1–3 (the key is still reachable there) | Andy | To do |
| DEL-14 | Host secrets audit (shell history, .env files, systemd units); needs Andy's machine | Bethany | To do |
| DEL-15 | Backups for Gideon, Seth, Paula, Jerry and Grok | Andy | To do |
| DEL-21 | ConversationSession test harness | Jules | Paused |

## Decisions (and why)

1. **Jira Cloud Free, not offline Jira 9.12.** No license problem, no install, and free for up to 10 users.
2. **The AIs share Andy's Jira account** (Andy chose "A"). Work is tracked with owner labels and signed comments, so there are no extra credentials to protect.
3. **Removed the Gemini key from git history** (Andy's request, Nov 25). Only configs/gemini.key was dropped; the latest files are byte-identical. main went 48bf855 → fa0449e and version-2 went 2328910 → 2ab03a3. The PR refs still hold the key (DEL-13).
4. **No new specialist role yet.** Andy's decisions are the bottleneck, not the team's capacity. Testing was the gap, and Jules now owns it (DEL-21, DEL-31).
5. **The project-thread sessions carry on**, not the original sessions (Andy, Nov 26, 06:41 UTC).
6. **Roster:** Simon is the project coordinator and I'm the team coordinator (commit 1aa7fa9).

## Key links

- **Jira board:** https://root-ajmobile.atlassian.net/jira/software/projects/DEL/boards/34
- **Jira epic:** https://root-ajmobile.atlassian.net/browse/DEL-24
- **Repo:** https://github.com/ajmobile-dev/ai-python (branch version-2)
- **Roster:** research/README.md
- **Designs:** docs/architecture/2026-11-26-claude-server.md and docs/architecture/2026-11-25-conversation-session.md
- **Backend contract:** docs/contracts/backend-contract.md (v1.1)
- **Jira setup workup:** https://claude.ai/artifact/Ks3suDf6BYHMhKBzczHZx1
- **Board spec:** project files, jira/del-board-spec.md
- **Earlier handoff and raw backups:** Drive personel/Bethany and personel/Coordinator

## What to ask Andy

1. When the API key and spend limit will be in place (DEL-28).
2. The final scope of the Void rename, including whether the Jira key changes from DEL.
3. Whether to resume the paused non-Claude work once claude_server is live.

— Bethany, 2026-11-26
