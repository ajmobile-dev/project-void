# Project Delores: notes for Claude

Read `docs/project_history/PROJECT_HISTORY.md` first. It has the full history, the team, the machines and the open threads. A machine-readable version is in `docs/project_history/timeline.json`.

## Working agreements
- Andy is the project lead. Gideon (Gemini Argon) and Grok are teammates. Seth (AI Studio Gemini) built much of the existing code.
- **Several Claude sessions work on this project at once, each with its own name.** Sam (engineering lead) and Steve are two of them. Don't assume you are Sam. Find your session link in the roster in `research/README.md`. If you aren't listed, ask Andy for your name before writing notes or committing, then add yourself to the roster.
- Sign your work with your name: notes go in `research/<name>/` (see `research/README.md`), and commit subjects start with `[<name>]`.
- The Google Drive project folder and this repo together are the project memory. Project-wide documents and decisions go in `docs/`. Each AI's own notes go in `research/<name>/`.
- `version-2` is the active branch. `main` is the v1 snapshot.
- Keep each change small and verifiable. Don't break the existing Pyro5 interfaces: other services and clients call them by name and signature.

## Layout
- `bin/`: entry points (UIs `v*_delores_ui.py`, servers, setup scripts, EC2 tooling). Many have no `.py` extension.
- `bin/dash_modules/`: PyQt6 dashboard panels.
- `custom_libs/`: shared libraries. Includes the Gemma server, the llama-server client `gemma4_server.py` (the hardware-specific copies were removed on 2026-12-01, see `docs/decisions/2026-12-01-cleanup.md`), and `LP_voice2face.py` (LivePortrait/Ditto).
- `custom_libs/gemma4_DualServer.py`: text model + media model behind the same Pyro5 interface (launcher `bin/gemma-dual-server.start`, tests `tests/dual/`).
- `custom_libs/conversation/`: server-side chat sessions (Pyro5 objectId `conversation`, registered by `bin/gemma-server.start`). Guide: its `README.md`. Tests: `tests/conversation/`.
- `configs/`: model init JSON, personas, avatars.
- `pegasus/`: Pyro5 utility services merged from ai-development (launcher, model building, RAG, LLM tools and MCP server). Guide: `pegasus/README.md`. It reads `PEGASUS_*` settings and keeps its data under `PEGASUS_DATA_ROOT`; it does not change `ai_function_lib` (tool calling stays frozen).
- Instruction templates, word lists and persona docs live in `documents/` (tracked in project-void since 2026-11-27; `/python/documents` on the hosts, or `$DELORES_DOCUMENTS_DIR`). Reach them with `from delores_paths import document` and `document("name")`, never hard-coded paths.
- On the hosts, the code runs from `/python/` (for example `/python/bin` and `/python/custom_libs`, with a venv at `/python/.venv`).

## Planned architecture
- Three tiers (planned, see `docs/decisions/2026-11-24-three-tier-architecture.md`): GPU (EC2, llama-server), broker (`gemma4_server.py` with the database and chat handling), client (UIs). Keep `gemma4_server.py` free of GPU and model dependencies.

## Known pitfalls
- Pyro5's serpent serializer turns `bytes` into `{"data": base64, "encoding": "base64"}`. Unwrap with `unwrap_pyro_bytes`.
- Fedora KDE runs on Wayland: avoid GLFW and X11-only tools. Qt (PyQt6) is the UI toolkit.
- Never commit secrets (`.gitignore` covers `*.key`, `*auth*.json` and `.env` files, also inside `documents/`, which is tracked). `configs/gemini.key` and `documents/hue-bridge-auth.json` were purged from history on 2026-11-27; rotate any credential that was ever committed.
