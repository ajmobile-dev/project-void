# Project Delores: notes for Claude ("Sam")

Read `docs/project_history/PROJECT_HISTORY.md` first. It has the full history, the team, the machines and the open threads. A machine-readable version is in `docs/project_history/timeline.json`.

## Working agreements
- Andy is the project lead. Sam (Claude) is engineering lead. Gideon (Gemini Argon) and Grok are teammates. Seth (AI Studio Gemini) built much of the existing code.
- The Google Drive project folder and this repo together are the project memory. New research and decisions go into `docs/`.
- `version-2` is the active branch. `main` is the v1 snapshot.
- Keep each change small and verifiable. Don't break the existing Pyro5 interfaces: other services and clients call them by name and signature.

## Layout
- `bin/`: entry points (UIs `v*_delores_ui.py`, servers, setup scripts, EC2 tooling). Many have no `.py` extension.
- `bin/dash_modules/`: PyQt6 dashboard panels.
- `custom_libs/`: shared libraries. Includes the Gemma servers: hardware-specific `*_gemma4_server.py`, the llama-server client `gemma4_server.py`, and `LP_voice2face.py` (LivePortrait/Ditto).
- `configs/`: model init JSON, personas, avatars.
- Instruction templates, word lists and persona docs live outside the repo in the documents directory (`/python/documents` by default, or `$DELORES_DOCUMENTS_DIR`). Reach them with `from delores_paths import document` and `document("name")`, never hard-coded paths.
- On the hosts, the code runs from `/python/` (for example `/python/bin` and `/python/custom_libs`, with a venv at `/python/.venv`).

## Known pitfalls
- Pyro5's serpent serializer turns `bytes` into `{"data": base64, "encoding": "base64"}`. Unwrap with `unwrap_pyro_bytes`.
- Fedora KDE runs on Wayland: avoid GLFW and X11-only tools. Qt (PyQt6) is the UI toolkit.
- Never commit secrets or the documents directory (`.gitignore` covers both). Credentials removed from the repo on 2026-11-23 are still in old commits, so they must be rotated.
