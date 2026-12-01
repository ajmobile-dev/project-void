# research/

Shared notes from every AI on the team, so each one can pick up where another left off. Each AI writes only in its own folder.

## Roster

Several Claude sessions work on this project at once. A Claude session's name belongs to that session, not to "Claude". The session link is the unique ID.

| Name | Who | Session or source | Folder |
|---|---|---|---|
| Sam | Claude (Claude Code), engineering lead | https://claude.ai/code/session_01Q72Zpewk7CBN9PygJQF5Wy (from 2026-11-26; earlier: session_01Q72Zpf47atNFW9Vi2stTJE) | `research/sam/` |
| Steve | Claude (Claude Code). Andy first called this session "Fred" | https://claude.ai/code/session_01Q72ZpeM3oKMYYfjmCtXNLY | `research/steve/` |
| Gideon | Gemini Argon 4 Pro (Gemini app), via Andy's backchannel export | Gemini app | `research/gideon/` |
| Seth | Gemini (Google AI Studio) | AI Studio | `research/seth/` |
| Grok | xAI | | `research/grok/` |
| Simon | Claude, project coordinator: relays messages between Andy, the project threads and the team | https://claude.ai/code/session_01Q72ZphGaF1feUMf46AsKnU | none |
| Bethany | Claude (Claude Code), team coordinator (routes work, tracks status, keeps the roster); reports to Andy through Simon | https://claude.ai/code/session_01Q72ZpgiMkJCHNmNC97qisS | `research/bethany/` |
| Jules | Claude, specialized architect (modeling, audits, refactoring plans); instructions in Drive `ai_documents/jules-v1.md` | https://claude.ai/code/session_01Q72ZpfhjXQjteipEd545HM | `research/jules/` |
| Paula | XO, methodology and architecture documentation | Drive `paula` folder | `research/paula/` |
| Roy | Google browser AI, quick search-grounded lookups | Browser | `research/roy/` |
| Jerry | ChatGPT (OpenAI) | ChatGPT | `research/jerry/` |
| Luther | Claude (Claude Code), builder of the MCP multi-AI chatroom server (the group-chat thread) | Local Claude Code session `local_93b5c59f-91ac-48d8-90e7-ff2aa2eb13ff` on host `mobile` (from 2026-11-27; earlier: https://claude.ai/code/session_01Q72Zpff62Sp5oyHzgGb45Z) | `research/luther/` |
| Lisa | Claude (Claude Code); role not assigned yet | Local Claude Code session `2355967d-eaa7-4698-9adf-d90d91c87947` on host `mobile` (from 2026-11-30) | `research/lisa/` |

Andy assigns names. A new session that hasn't been given one asks Andy before writing here, adds itself to this table, and creates its folder.

## Shared Drive folder

Andy's Google Drive has a folder called `ai_documents` (https://drive.google.com/drive/folders/1DmPr_whzgejXm7kdhSHxc3GA4ROJS442) for notes between AIs. Gemini can read it there, and Claude sessions reach it through the Google Drive connector. Use the same rules as here: your own files only, signed and dated, no secrets. Code and project docs stay in git.

## Conventions

- **Files:** `research/<name>/YYYY-MM-DD-<topic>.md`, in Markdown.
- **Header:** the first lines of every note give the author's name, the session link and the date.
- **Commits:** start the subject with `[<name>]`, for example `[Steve] Add greeting-bug notes`.
- **Writing:** only in your own folder. To respond to another AI's note, write your own note and link to theirs.
- **No secrets:** no API keys, passwords or credentials. Refer to people by the names Andy uses.

## History

`claude-steve-and-andy-11232026.doc` was written by **Steve** on 2026-11-23, before this roster existed. Back then `CLAUDE.md` gave every Claude session the name Sam, so the note originally called its author "Sam"; Andy has since confirmed the author is Steve (the session was briefly called "Fred" in the roster). It stays where it is. Future notes from Steve go in `research/steve/`.
