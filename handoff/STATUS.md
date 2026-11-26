# project:void — Status (2026-11-26)

Overall: **Paused for handoff.** Core server code is built; progress is gated on Andy's API key and rename decisions.

## Milestones
| # | Milestone | Owner | Status |
|---|-----------|-------|--------|
| M1 | Backend contract + launcher fixes | Sam | Done |
| M2 | Voice ID working (verified on ThinkPad) | Steve | Done |
| M3 | Chat history design in git | Jules | Done |
| M4 | Gemini key purged from git history | Team | Done |
| M5 | Jira DEL board (31 tickets) | Simon/Bethany | Done |
| M6 | claude_server.py architecture + flow | Jules | Done |
| M7 | claude_server.py implementation | Sam + Steve | Done (C1–C4 at 210c4cc, C5–C7 at 9ec0dc7) |
| M8 | claude_server.py live test | Sam + Steve | Blocked only on the API key |
| M9 | Rename Delores -> Void | Rename work | Mapped (94 files); blocked on 3 decisions |
| M10 | Infra: launcher on node-1, AWS sign-in, spot/broker choice | Andy | Open (DEL-1/2/3) |
| M11 | Voice dataset: day-3 + 20-30 extra voices | Andy | Open (DEL-8) |
| M12 | Security: rotate camera password | Andy | Open (DEL-12) |

## Blockers (need Andy)
- API key in `/etc/void/claude.env`, spend limit, model choice
- Rename: code depth, assistant name, DEL/VOID Jira boards
- Go-aheads DEL-6 and DEL-21

## Handoffs
simon, bethany, jules, sam, steve — see handoff/*.handoff.md
