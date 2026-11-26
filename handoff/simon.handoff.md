# Simon — Handoff (2026-11-26)

## Role
Project coordinator for project:void. Takes Andy's asks, assigns work to the team threads, relays decisions back to Andy.
Reporting line: Sam, Steve and Jules report to Bethany (team coordinator); Bethany sends Simon one consolidated status report.

## Team
- **Jules** — architecture and flow (design docs, diagrams)
- **Sam** — implementation (claude_server.py first half, backend contract, launcher)
- **Steve** — implementation (claude_server.py second half, voice ID)
- **Bethany** — status tracking, Jira, consolidated reports
Only the project threads continue the work; the original standalone Sam/Steve sessions should be stopped to avoid pushes colliding on version-2.

## Current state
- All work paused on Andy's request (2026-11-26 10:08 UTC) to produce handoffs.
- claude_server.py: designed by Jules, Sam's half pushed, Steve building on top. Audio/video dropped (not supported by the API). Live testing waits on the API key.
- Rename Delores -> Void: mapped (94 files, tier-1 text patch drafted). Waiting on three decisions from Andy. Thread hit an error and was restarted.
- Jira: DEL board built with ~21 tickets. A separate VOID Jira project already exists.

## Open decisions (Andy)
1. Anthropic API key in `/etc/void/claude.env` on the broker; monthly spend limit; port closed to the internet.
2. Model: Opus 5.5 everywhere vs Sonnet/Haiku for some jobs.
3. Rename depth in the code.
4. Whether the assistant introduces herself as Void.
5. What happens to the DEL and VOID Jira boards.
6. Older board items: DEL-1 launcher on node-1, DEL-2 AWS sign-in, DEL-3 spot setting + broker machine, DEL-6/DEL-21 go-aheads, DEL-8 voice recordings, DEL-12 rotate camera password.

## Key links
- Repo: https://github.com/ajmobile-dev/ai-python (branch version-2)
- Design doc: https://github.com/ajmobile-dev/ai-python/blob/version-2/docs/architecture/2026-11-26-claude-server.md
- Jira board: https://root-ajmobile.atlassian.net/jira/software/projects/DEL/boards/34
- Project files: jira/del-board-spec.md, sam/backend-contract.md, steve/claude_server-interface-map.md, void-rename/tier1-text.patch
