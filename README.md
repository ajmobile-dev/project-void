# ai-development

Personal AI development workspace: local and cloud LLM servers (Gemma 4, llama.cpp, Intel), voice (STT/TTS, voice cloning), talking-head avatars (Audio2Face, LivePortrait), the Delores UI and dashboards, and EC2 tooling.

Scripts assume the repository is checked out at **`/python`** (many paths are hard-coded, for example `/python/configs/init.questions.lst`).

## Layout

| Folder | Contents |
|---|---|
| `bin/` | Runnable scripts and servers: model servers, UI clients, setup/install scripts, EC2 helpers. |
| `bin/archived_bin/` | Older versions of scripts that have been superseded. Kept for reference. |
| `bin/dash_modules/` | Dashboard widgets used by `bin/deloresOS*.py`. |
| `custom_libs/` | Shared Python libraries (audio, TTS/STT, LLM utilities, webcams, AWS). Has its own `README.md`. |
| `custom_libs/archived/` | Superseded library versions. |
| `custom_libs/dashboards/` | The dashboard package (`dash_v1.py` + its own `dash_modules/`). |
| `ai_functions/`, `ai_function_lib/` | Small function-calling and llama.cpp client/server examples. |
| `configs/` | Model init configs, personas, avatar assets, tokenizer config. |
| `documents/` | Prompt and instruction templates, personas, model lists, research notes. |

## Current versions

Where several versions of a script exist, the newest one stays in place:

| Script | Current version |
|---|---|
| Delores UI | `bin/v6_delores_ui.py` |
| UI LLM client | `bin/v4_ui_llm.client` |
| Gemma 4 server (avi optimized) | `bin/v4_gemma4_server-avi_optimized` |
| Model interface | `bin/@model.interface_v4.py` |
| Personality mixer | `bin/personality_mixer_v5` |
| OpenGL interface | `bin/opengl_interface_v3_new_ui.py` |
| PocketTTS streaming client / server | `bin/pockettts-streaming-client_v2.py`, `bin/pockettts-streaming-server_v2.py` |

## Secrets

Keys are **not** stored in the repository. Put them in place by hand on each machine; `.gitignore` keeps them out of commits:

- `configs/gemini.key`: Gemini API key
- `documents/hue-bridge-auth.json`: Philips Hue bridge credentials

## Version 2 cleanup

The `version-2` branch reorganizes the repository without changing any code. `main` still has everything exactly as it was.

- **Archived:** 24 older script versions moved to `bin/archived_bin/`, and 2 old library versions to `custom_libs/archived/`. A file was only moved if no other file in the repo references it by name. Older versions that are still referenced were left where they are: `v4_delores_ui.py`, `v5_delores_ui.py`, `llama_cpp.server`, `deloresOS.py`, `custom_libs/Audio2faceServer.py`, `custom_libs/_webcam_utils.py`, `documents/core_instructions.txt`.
- **Removed:** 14 backup copies (`.bak`, `.BACKUP`, `-backup`, `_PREVIOUS`) whose live file still exists, 5 duplicate research documents (copies remain in `documents/llama_cpp_tts_research/`), 2 log files, 2 stray error-output files named `1`, the empty `README.txt`, and Eclipse project metadata.
- **Untracked:** `configs/gemini.key` and `documents/hue-bridge-auth.json`.
- **Added:** this README and a `.gitignore`.
