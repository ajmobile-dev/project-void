# ai-development

Personal AI development workspace: the AI assistant's Gemma 4 servers, voice
(speech in/out, voice cloning, speaker ID), talking-head avatars, the Delores
UI and dashboards, EC2 tooling, and, new in this version, **`pegasus/`**: the
assistant's utility services as Pyro5 classes, organised by the Pegasus
service inventory.

Scripts assume the repository is checked out at **`/python`**.

## Branches

| Branch | What it is |
|---|---|
| `version-3` | This version: `pegasus/` merged with Gideon's gold standard (dual-mode launcher, spot fine-tuning, scratch-to-spot-tune pipeline, LLM tool exporter and MCP server; Luther, 27 November 2026). See `pegasus/README.md` and `pegasus/docs/MERGE_REPORT.md`. |
| `version-2` | Consolidated, with the `pegasus/` service package (Beck, 27 November 2026). |
| `version-1` | The previous `version-2`: the November reorganisation with every script, archive and older version. Anything removed here is there. |
| `main` | The original snapshot. |

`BECK_REPORT.pdf` in this folder describes every version-2 change; `MANIFEST.csv` lists every file of version-1 with what happened to it.
For version-3, `pegasus/docs/MERGE_REPORT.md` describes the merge and `pegasus/docs/MERGE_MANIFEST.csv` maps every file of
both gold standards (and the 275 legacy files) to its place in `pegasus/`.

## Layout

| Folder | Contents |
|---|---|
| `pegasus/` | Pyro5 utility services (see below), dual-mode launcher, cluster manifest, tests. |
| `pegasus/tooling/` | LLM tool registry, router (`pegasus.tools`), exporters (OpenAI/Gemma JSON, MCP, ai_function_lib module) and the MCP server. |
| `pegasus/model_setup_and_init/` | Tokenizers, datasets, token counting, model creation, pretraining, fine-tuning (with Andy's size catalog and vocabulary guide). |
| `pegasus/llm_database_stuff/` | RAG (pgvector or in-memory), document ingestion, Postgres, SQL batch loading. |
| `ai_function_lib/` | Tools the Gemma servers load for the model (`ajmobile_utils.py`), now backed by pegasus. |
| `bin/` | Runnable servers, UIs and scripts that hosts run from `/python/bin`: Gemma servers and runners, Delores UI, avatar servers, TTS servers, setup and provisioning scripts. |
| `bin/dash_modules/` | Dashboard widgets used by `bin/deloresOS*.py`. |
| `custom_libs/` | Libraries the runtime imports (`gemma4_server.py`, hardware servers, Audio2Face, LivePortrait, audio, TTS server, webcam, face ID, shell helpers) and the vendored SouraTTS package. |
| `configs/`, `documents/` | Model init configs, personas, avatar assets, prompts, instruction templates, model lists. |

## Pegasus services

Start any set of services on one Pyro5 daemon (default 127.0.0.1:5440), or one service per port in
cluster mode (ports and node roles in `pegasus/cluster_manifest.json`):

```bash
python3 /python/pegasus/launcher/serve.py --list
python3 /python/pegasus/launcher/serve.py --services time,weather,news,aws --port 5440
python3 /python/pegasus/launcher/serve.py --node void-0
python3 /python/pegasus/launcher/serve.py --cluster --service spot_finetune
```

Expose the services to Claude (MCP) or export them as tool definitions for Gemma/FunctionGemma:

```bash
python3 -m pegasus.tooling.mcp_server --remote 127.0.0.1:5440
python3 -m pegasus.tooling.export --format openai --services weather,news,time
```

Call one method without a daemon, for example from a shell script:

```bash
python3 /python/pegasus/launcher/call.py weather current '{"place": "Queens, NY"}'
```

| Pegasus service | Object id | Replaces |
|---|---|---|
| Time and calendar | `pegasus.time` | `get_the_time`, timing helpers |
| Weather | `pegasus.weather` | `google_weather_*`, wttr.in helpers |
| News | `pegasus.news` | `google_rss_call`, `news1010wins`, `1010wins_call_v2` |
| Routes and traffic | `pegasus.routes` | `google_routes_call` |
| System and files | `pegasus.files`, `pegasus.system`, `pegasus.network` | `os_search_utils`, `ram_utils`, `net_functions`, `scan_host_ports` |
| Media | `pegasus.media` | YouTube downloaders, `trim_screencast`, `clip_audio`, AVIF conversion |
| Speech out | `pegasus.speech_out` | `text2speech`, `emotts`, `pocket_tts_utils`, REST speaker services, `clone_voice` |
| Speech in, speaker ID | `pegasus.speech_in`, `pegasus.speaker_id` | `speech2text`, `voice_input`, `voicedb`, `voice_service` |
| Smart home | `pegasus.smart_home` | `harmony_hub`, `apple-tv` |
| AWS | `pegasus.aws` | `aws_*`, `ec2.*`, `_ec2.*`, spot launch, image import |
| Cameras, faces, images | `pegasus.cameras`, `pegasus.faces`, `pegasus.image_gen`, `pegasus.video` | RTSP/webcam scripts, `bounding_boxes_v2`, `webcam_recognizer`, `create_img` |
| Model operations | `pegasus.model_ops` | `hf_model2guff`, `gemma-4.quantize.and.gguf`, Gemini key checks |
| Web, shell | `pegasus.web`, `pegasus.shell` | `_web`, `py_chrome`; allowlisted status commands |
| Inference | `pegasus.inference` | local/HF-API generation and vision |
| Model setup | `pegasus.tokenizer`, `.token_counter`, `.datasets`, `.model_factory`, `.pretraining`, `.fine_tuning` | the model-building scripts of `old_python_stuff` (both gold standards) |
| Spot fine-tuning | `pegasus.spot_finetune` | Gideon's real-time LoRA service (warm base model, hot-swapped adapters) |
| Pipeline | `pegasus.pipeline` | tokenizer -> packed dataset -> model -> pretrain -> readiness gate -> spot tune |
| LLM tools | `pegasus.tools` | hand-written tool wrappers: lists and calls every service method as a tool |
| RAG, documents, Postgres | `pegasus.rag`, `.documents`, `.postgres`, `.sql_batch` | FAISS/pgvector examples, `pgdbConnector`, `generate_sql` |

Methods that change things (EC2 start/stop/resize/launch) return a plan
unless called with `confirm=True`. Pyro5 has no authentication: keep the
port on localhost or a firewalled private network.

## Configuration

Settings are read as `PEGASUS_<NAME>`, falling back to `BECK_<NAME>`. Paths resolve under `PEGASUS_DATA_ROOT`
(or `BECK_DATA_ROOT`; default `~/pegasus_data`; on hosts `/python/data` fits). Keys and
credentials come only from the environment: `GOOGLE_SERVICES_SPI_KEY` (as set in `/etc/profile.d/ajmobile_env.sh`),
`GEMINI_API_KEY`, `HF_TOKEN`, AWS credentials, `BECK_PG_DSN`, and camera URLs as `PEGASUS_CAMERA_<NAME>_URL`.
Other settings: `PEGASUS_AWS_REGION`, `PEGASUS_EC2_KEY_NAME`, `PEGASUS_WEB_ALLOWLIST`/`BECK_WEB_ALLOWLIST`,
`PEGASUS_SHELL_ALLOWLIST`, `PEGASUS_VOICE_DIR`, `PEGASUS_FACE_DIR`, `PEGASUS_VOICE_IDS`, `PEGASUS_SOURATTS_WEIGHTS`.

Install: `pip install -r pegasus/requirements.txt` (core) and the lines you need from `pegasus/requirements-extras.txt`.
Tests: `python3 -m pytest pegasus/tests -q`.

## Current versions of runtime scripts

| Script | Current version |
|---|---|
| Delores UI | `bin/v6_delores_ui.py` (v4 and v5 removed; the `merge_*` patchers that target v5 are already applied in v6) |
| Gemma 4 server | `custom_libs/gemma4_server.py`; hardware servers `G4dn_12xlarge`, `G7_2xlarge`, `G7e_2xlarge` (with `bin/run_*`), `bin/apple_gemma-4-server-final` (Mac), `bin/function_tooling_g7e.2xlarge_gemma-4-server-final.py` (tools) |
| Gemma desktop client | `bin/gemma-4-ui-client` (launched by `gemma-4-ui-client.sh`) |
| Personality mixer | `bin/personality_mixer_v5` |
| Pocket-TTS streaming client / server | `bin/pockettts-streaming-client_v2.py`, `bin/pockettts-streaming-server_v2.py` |

## Secrets

Keys are **not** stored in the repository; `.gitignore` keeps `configs/gemini.key` and
`documents/hue-bridge-auth.json` out. The old NVR password that was in `bin/stream.rtsp` (Jira DEL-12) is gone
from this version; it remains in git history (version-1, main) but no longer works.
