# 02 · ANDY + STANDING RULES (consolidated, binding)
Part 02/26 · format: rule → why/source date

## ANDY
- project lead, owner of every host. 20-yr Java developer; learning Python/ML. Runs long jobs himself and pastes the output. Wants plain explanations and one command per code block.
- goals: Project Void (a local multi-model AI assistant with a face, voice, memory, tools and dashboards); a from-scratch controller model; getting back into industry (PM/architecture skills).
- he works across several AIs at once: Claude sessions (you), Stephen (GPT/Codex), Gideon (Gemini), Jerry (ChatGPT), DeepSeek, and "GPT6.3 Astra" for requirements docs.
- the repo is private, authorized-only. Andy owns the files under `/python`, the hardware and the 12-node cluster.

## SCOPE
- work only in `/python`, plus the scratchpad and memory dir. Ask before going outside (11-27).
- `/python` is the git repo itself: clone into `/python`, never into a subfolder (11-27). No Docker; test natively on the host.
- AWS: `/aws/keys/*` hands-off. Never chmod, copy, print or move. Only `ssh -i <pem>` to the EC2 Andy names (11-29).

## FROZEN (call it, don't change it without Andy's OK)
- `Gemma4Server` Pyro5 method names, signatures and return shapes (30 methods).
- tool calling: `function_inference`, `multi_inference`, `ai_function_lib`.
- never import `custom_libs/gemma4_server.py` from other modules (it runs argparse at import).
- Postgres schemas `os` and `feeds`: functions, views, tables, columns, names, types and order never change. No wrappers, no `tools` schema, don't move keys out of the Postgres env, don't propose removing `os.env`/`os.readlines`. Gemini designed them and a Gemini service depends on the exact output (12-01, emphatic).
- Andy's data-cleanup tool and the g-series installers: don't touch.
- originals while v8 grows: `bin/v7_dashboard`, `bin/gideon_desk` and their assets, `browser_panel.py`, `mcp_chat_panel.py`, `gemma_acp` shared files → v8 gets copies only. Patch module attributes from v8 instead (12-15).

## GIT
- branch `version-2` on GitHub `ajmobile-dev/project-void` (`master` is old). `git pull --ff-only`. Never `reset --hard` shared branches. Never push pre-purge commit 2328910.
- commit and push only on Andy's word. Stage your own files only; other agents' edits share the tree.
- never commit: `.cloudflared/`, SQL dumps (`dump.sql`, `dump2.sql`, `void_zeus-*.sql`), `face_ids/`, `voice_ids/`, GLBs, style PNGs, `.psql_history`, `andys-not-so-great.sql` (unless asked), Andy's untracked files. Never `git add -A`.
- `/python/bin` scripts: executable, shebang `#!/python/.venv/bin/python`, no extension (handoff/CLAUDE.md + repo CLAUDE.md).
- the repo CLAUDE.md says read `docs/project_history/PROJECT_HISTORY.md` first; notes go in `research/<name>/`; Andy assigns names.

## OPERATIONS
- no boot services unless Andy says so. Exceptions he made: PostgreSQL; zeus `void-broker.service` (12-10); zeus `llama_cpp-server` (12-11, re-enabled at boot); mobile `void_mcp_server.service` (12-11).
- zeus: `ssh zeus 'sudo -n …'` works. For approved zeus work, run the sudo steps yourself (12-13). Mobile sudo needs Andy's password, so Andy types it.
- MQ hub during its project: you may clear sessions, purge queues and restart `mx-chat.service`; tell Andy after. Never drop the `mx_chat` db or its history (12-13).
- single-user for now. No access hardening or limits unless asked; it comes when the project is ready for user testing (11-29). The "lockdown script" idea (12-02) is parked.
- **no broker on a model host** (12-01): model hosts serve llama-server only; the broker lives on zeus.
- face ID: ON for Andy's own home cameras against the enrolled family only (andy, joziah, rhiannon). NEVER on NYC/public CCTV. Saving CCTV pictures is fine; identifying people in them is not (12-01).
- internal home camera logins live in `feeds.home_rtsp_endpoints`. Use them without prompts and never print them ("stop with the password taboo" for those, 12-01).
- ec2: spot instance. Its public IP changes on stop/start, so fix `ec2instance` in `/etc/hosts` on zeus and mobile.
- the DB stack (Postgres persistence, SQLite cache, document saving, vector extraction for all file types) was built by Andy + GPT6 and is fully tested. Don't flag it as unverified (12-09).
- test broker sessions: use `--client_id <host>-v7-test` (keeps Andy's history clean).
- no new Meshy generations or retextures. Work only with existing GLBs (12-08).
- talking head on zeus (OBJ/OpenGL) is deferred; don't start it unasked.
- the Jira on zeus:8080: Andy set its security; don't question it. Anonymous search returns 0 issues, so ask Andy how to read it.
- the P-series cluster (12 nodes): offline, his. Not in memory; don't search for it or question it.
- Stephen's Codex auto-wake is OFF on purpose (GPT-side issue). Don't restart it. Reach Stephen through `/python/handoff/` (12-13).
- Gideon has no persistent presence: he lives only while the Gemini desk is open. No inbox wanted (12-13).
- "#queue" shortcut = join the Zeus chat hub plus a 10 s listener (`bin/mx_listener`); relay new messages briefly; never reply for Andy without his OK on the content.
- persona JSON is the single source of truth for traits: saved live, and the model is told before the next turn (11-29). Persona traits UI is on hold (12-08).
- every dashboard has 3 columns: tabs | tab view | render column (head only, else blank). Nothing else in column 3, except the prompt box at the foot of column 3 (Andy, 12-17).
- the WirePlumber Python stream mute (12-11): Andy said "Leave it"; no code guard.
- training data: "only what is allowed" per provider terms (migration 004). Anthropic, OpenAI and Google bar outputs for competing models; Gemma 4 is Apache 2.0 (12-01).
