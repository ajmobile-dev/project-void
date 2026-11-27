# ai-python

Project Void (formerly Delores): Andy's personal, embodied AI companion. This repository holds the
runtime the hosts run from `/python` (Gemma and Claude servers, the Delores/Void UI, voice, face,
kiosk and EC2 tooling) and, since 2026-11-27, **`pegasus/`**: the assistant's utility services as
Pyro5 classes, merged in from `ajmobile-dev/ai-development` (branch `version-3`).

Start with `CLAUDE.md`, `docs/project_history/PROJECT_HISTORY.md` and `handoff/STATUS.md`.

Scripts assume the repository is checked out at **`/python`**.

## Branches

| Branch | What it is |
|---|---|
| `combined` | `version-2` plus ai-development `version-3` (`pegasus/`), merged by Luther on 2026-11-27, waiting for review. |
| `version-2` | The active branch. |
| `main` | The v1 snapshot; merges into it only by pull request. |

## Layout

| Folder | Contents |
|---|---|
| `bin/` | Entry points the hosts run from `/python/bin`: UIs (`v6_delores_ui.py`; v5 kept as reference), broker and Claude launchers (`gemma-server.start`, `claude-server.start`), Gemma servers and runners, avatar and TTS servers, setup and EC2 scripts. |
| `bin/dash_modules/` | PyQt6 dashboard panels. |
| `custom_libs/` | Shared libraries: `gemma4_server.py` (llama-server client), `claude_server.py`, hardware-specific Gemma servers, LivePortrait/Ditto (`LP_voice2face.py`), audio, webcam, face ID, `delores_paths.py`. |
| `configs/` | Model init JSON, personas, avatars. |
| `ai_function_lib/`, `ai_functions/` | Tools the Gemma servers load for the model (frozen for Andy's tool-calling rework). |
| `pegasus/` | Pyro5 utility services: dual-mode launcher, cluster manifest, model building (tokenizers, datasets, model factory, pretraining, fine-tuning, spot fine-tuning, pipeline), RAG and databases, 21 utility services, and an LLM tool layer (OpenAI/Gemma JSON, MCP server). See `pegasus/README.md`. |
| `voice_training/`, `voice_models/` | Voice-ID training audio and adapters (Steve). |
| `docs/` | Project history, architecture, the backend contract, decisions, requirements. |
| `docs/ai-development/` | Beck's `BECK_REPORT.pdf` and `MANIFEST.csv` from the ai-development consolidation. |
| `documents/` | Instruction templates, personas, word lists, model lists, prompt templates (no credentials). |
| `handoff/` | Team handoffs and `STATUS.md`. |
| `research/` | Each AI's notes (`research/<name>/`) and the roster (`research/README.md`). |

Instruction templates, personas and word lists are in `documents/` (`/python/documents` on the hosts, or
`$DELORES_DOCUMENTS_DIR`), read through `delores_paths.document()`. Credentials never go there.

## Pegasus quick start

```bash
python3 /python/pegasus/launcher/serve.py --list
```

```bash
python3 /python/pegasus/launcher/serve.py --services time,weather,news --port 5440
```

```bash
python3 /python/pegasus/launcher/call.py system preflight '{"num_parameters": 54145536, "workload": "full_train"}'
```

Pyro5 has no authentication: keep every port (Pegasus 5440 and 9101-9137, Gemma 3080/3081, Claude 3082,
face 9110) on localhost or a firewalled private network. Pegasus settings are read as `PEGASUS_<NAME>`, falling
back to `BECK_<NAME>`; its data root is `PEGASUS_DATA_ROOT` (default `~/pegasus_data`). Full guide:
`pegasus/README.md`; merge write-up: `pegasus/docs/MERGE_REPORT.md`.

## Secrets

Never commit keys or tokens. Credentials come from the environment or root-only env files
(for example `/etc/void/claude.env`, mode 600). `configs/gemini.key` and `documents/hue-bridge-auth.json`
were purged from the history of this repository and ai-development on 2026-11-27; clones made before that
must be re-cloned or reset before anyone pushes from them.
