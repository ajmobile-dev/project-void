# Pegasus

Pyro5 utility services for Project Void, merged from Beck's and Gideon's gold standards
(Luther, 27 November 2026). Every service is a Python class whose public methods take and
return JSON/serpent-safe data. The same methods are served over Pyro5, called from the
command line, and exported as tools for LLMs (Gemma/FunctionGemma JSON, MCP for Claude,
plain Python callables for `ai_function_lib`).

Full write-up: `docs/MERGE_REPORT.md`. File-by-file lineage: `docs/MERGE_MANIFEST.csv`.

## Layout

| Folder | What it holds |
|---|---|
| `common/` | `config` (PEGASUS_/BECK_ settings), `paths` (data-root sandbox), `serialization` (`@service_method`, bytes), `schema` (JSON Schema from type hints), `errors` (coded errors), `jobs` (background jobs with progress and cancel), `manifest`, `preflight` (RAM/VRAM checks), `pyro_service` (base class) |
| `launcher/` | `serve.py` (multiplexed or cluster mode), `call.py` (one call from the shell), `client_example.py` |
| `model_setup_and_init/` | tokenizer, token counter, datasets, model factory, pretraining, fine-tuning, **spot fine-tuning**, **pipeline**, `collate.py`, `configs/` (Andy's `llm_configs.json` and `vocab_guide.json`, catalogs) |
| `llm_database_stuff/` | RAG (memory or pgvector), embeddings, documents, Postgres, SQL batch scripts |
| `utilities/` | time, weather, news, routes, files, system, network, media, speech in/out, speaker ID, smart home, AWS, cameras, faces, image generation, video, model ops, web, shell, inference |
| `tooling/` | tool registry, risk policy, router (`pegasus.tools`), exporters, MCP server |
| `cluster_manifest.json` | per-service ports (Gideon's 9101-9115, 9110 left to Audio2Face) and node roles |
| `tests/` | 177 tests: minimal broker runs (Pyro5 + pytest only) and full ML runs (CPU end to end) |

## Run

```bash
pip install -r pegasus/requirements.txt              # Pyro5, requests, psutil
pip install <lines you need from pegasus/requirements-extras.txt>

python -m pegasus.launcher.serve --list                               # services, ports, tiers, nodes
python -m pegasus.launcher.serve                                      # everything on 127.0.0.1:5440
python -m pegasus.launcher.serve --node broker --legacy-ids           # the manifest's broker services
python -m pegasus.launcher.serve --cluster --service spot_finetune    # one service on its own port (9107)
python -m pegasus.launcher.serve --cluster --service pretraining --host 10.0.0.5 --nathost 172.31.2.221 --ns
python -m pegasus.launcher.call system preflight '{"num_parameters": 54145536, "workload": "full_train"}'
python -m pegasus.launcher.call --remote 127.0.0.1:5440 weather current '{"place": "Queens, NY"}'
```

Pyro5 has no authentication. Both modes bind to 127.0.0.1 unless told otherwise and print a
warning banner for any other address. Never expose these ports to the internet.

## LLM tools: write once, call anywhere

Every `@service_method` is a tool named `<service>__<method>` with a JSON Schema built from its
type hints and a risk level: **read**, **write** or **destructive** (deletes data, spends money,
runs commands, writes to a database, controls devices). Destructive tools are left out of
exports unless asked for, and every call to one must carry `confirm: true`.

```bash
python -m pegasus.tooling.export --format openai --services weather,news,time > tools.json   # Gemma / FunctionGemma
python -m pegasus.tooling.export --format mcp --max-risk read
python -m pegasus.tooling.export --format pylib --services weather,time,news --out ai_function_lib/pegasus_tools.py
python -m pegasus.tooling.mcp_server --remote 127.0.0.1:5440          # MCP over stdio
claude mcp add pegasus -- /python/.venv/bin/python -m pegasus.tooling.mcp_server --remote 127.0.0.1:5440
```

Over Pyro5, `pegasus.tools` offers `list_tools(format, services, max_risk)` and
`call_tool(name, arguments, confirm)`. Calls never raise for a bad request: they return
`{"ok": false, "code": "bad_argument" | "needs_confirmation" | "unknown_tool" | ..., "error": "..."}`
so a model can correct itself.

## Scratch pretraining to a spot-tuned model

```python
import Pyro5.api
P = lambda name: Pyro5.api.Proxy(f"PYRO:pegasus.{name}@127.0.0.1:5440")
P("model_factory").list_presets()                       # llama-26m, llama-54m, llama-113m, llama-303m (exact sizes)
P("pipeline").plan({"workdir": "pipelines/run1", "corpus": "corpus/tinystories",
                    "tokenizer": {"vocab_size": 16000}, "model": {"preset": "llama-54m"}})
job = P("pipeline").start({
    "workdir": "pipelines/run1", "corpus": "corpus/tinystories",
    "tokenizer": {"vocab_size": 16000}, "dataset": {"block_size": 1024},
    "model": {"preset": "llama-54m"},
    "pretrain": {"max_steps": 20000, "per_device_train_batch_size": 32, "lr_scheduler_type": "wsd"},
    "gate": {"ppl_threshold": 20},
    "spot": {"samples": [{"prompt": "System status: ", "completion": "all subsystems nominal."}],
             "adapter_name": "void_voice_patch", "max_steps": 15}})
P("pipeline").job_status(job["job_id"])                 # step-by-step progress; cancel_job() stops cleanly
```

Each step can also be called on its own service. What the merged stack guarantees:

* a new model must start at a loss near ln(vocabulary) or it is not saved (`[bad_init]`);
* packed pretraining data keeps its EOS separators trainable (`collate.py`);
* transformers 5 settings only (integer warmup steps, `warmup_stable_decay`, no removed arguments);
* training reports perplexity, bits per byte, gradient/loss spikes, completion probes and an SFT-readiness verdict;
* GPU work runs a RAM/VRAM preflight first and fails with `[needs_gpu]` / `[insufficient_vram]` instead of an OOM.

Spot fine-tuning teaches format and phrasing to a model that already knows the words. LoRA
does not train embeddings, so text made of tokens the base model never saw (for example
capitalised words after a lowercase-only pretraining corpus) will not be learned.

## Configuration

Settings are read as `PEGASUS_<NAME>` with `BECK_<NAME>` as fallback:
`DATA_ROOT` (default `~/pegasus_data`), `ALLOWED_DIRS`, `PYRO_HOST`, `PYRO_PORT` (5440), `PYRO_NATHOST`,
`PYRO_NS_HOST`, `PYRO_NS_PORT` (9090), `MANIFEST`, `NODE_NAME`, `CLUSTER_ENV`, `SKIP_PREFLIGHT`,
`WEB_ALLOWLIST`, `RAG_STORE` (memory or pgvector), `PG_DSN`, `SPOT_ADAPTER_DIR`, `TOOLS_REMOTE`.
`/etc/void/cluster.env` is read only with `serve.py --cluster-env` and never overrides a set variable.
Keys come only from the environment (`HF_TOKEN`, `GEMINI_API_KEY`, `GOOGLE_SERVICES_SPI_KEY`, AWS credentials).

## Tests

```bash
python -m pytest pegasus/tests -q          # 177 passed on Python 3.12 with the ML stack (CPU)
python -m ruff check pegasus               # settings in pegasus/ruff.toml
```

With only Pyro5 and pytest installed (a broker host), 166 pass and 6 skip.
