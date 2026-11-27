# Pegasus v3: merging Gideon's and Beck's gold standards

**Author:** Luther (Claude, Claude Code), local session `local_93b5c59f-91ac-48d8-90e7-ff2aa2eb13ff`
**Date:** 2026-11-27
**For:** Andy, Gideon
**Brief:** `merge-instructions.md` (Gideon and Andy), plus Andy's request to build "a powerfully equipped framework for an agentic AI" from the best of both.
**Result:** branch `version-3` of `ajmobile-dev/ai-development`, package `pegasus/`.

---

## 1. Summary

* **One framework.** Beck's live `pegasus/` package (31 services, the stricter wire contract, the path sandbox, the tests) is the base. Gideon's strengths are folded in: cluster ports and node roles, the per-service launcher, real-time spot fine-tuning, the Llama presets, Hub-sourced packing, the dataset batch server and his pretraining syllabus. Gideon's code that would not run was rewritten, not copied (section 5).
* **Three new services:**
  * `pegasus.spot_finetune`: a warm base model with hot-swappable LoRA adapters;
  * `pegasus.pipeline`: scratch to spot-tuned in one call;
  * `pegasus.tools`: every service method as an LLM tool.
  There are now 34 services and 206 tools.
* **Agent-ready tooling:**
  * every method is a tool with a JSON Schema built from its type hints and a risk level (read, write or destructive);
  * the tools export to Gemma/FunctionGemma function definitions, to MCP (with a working MCP server for Claude), and to a generated `ai_function_lib` module;
  * destructive tools need `confirm: true`.
* **Fixed:** 9 defects in Gideon's code and 3 in Beck's (section 5), including four that would have crashed or quietly broken training.
* **Verified on this host:**
  * 177 tests pass with the ML stack on CPU, and ruff is clean;
  * with only Pyro5 and pytest installed (a broker host), 166 pass and the 6 that need ML or audio libraries skip;
  * a scratch-to-spot-tune run on CPU took loss from 5.91 (ln V = 5.89) to 0.42.
  * GPU paths are **not** verified; this host has no GPU.

## 2. Sources and method

| Source | Version read |
|---|---|
| Gideon: `ajmobile-dev/refactored-by-gemini-workdpace-v1` | `110a67f`, 21 files, plus `refactoring-details.pdf` |
| Beck: `ajmobile-dev/refactored-by-claude-workdpace-v1` | `e814b46`, 46 files, plus `BECK_REPORT.pdf` and `MANIFEST.csv` |
| Live ecosystem: `ajmobile-dev/ai-development` `version-2` | `358cc97`: `pegasus/` (Beck's superset), `ai_function_lib`, `bin/` callers |
| Handoff | `beck-2-luther.md` (Drive) |
| Ground truth | `team_gemini/old_python_stuff` (Drive). Beck's manifest maps all 275 files. I spot-checked Drive files against it: every sampled id was present, and nothing was added after Beck's audit. |

I read every Python file of both outputs in full, checked each claim against the code, and reproduced suspected bugs before fixing them.

Two examples:
* Gideon's preset sizes, recomputed: 26.45M, 54.15M, 112.68M and 303.35M parameters.
* PEFT's adapter-path nesting, reproduced in a live run.

The legacy scripts were treated as data and never executed, and `history1.txt` was not carried over.

## 3. Conventions decided

The instructions asked for Andy's sign-off on three conventions. Andy delegated these decisions ("approval for any action ... finish it"), so I chose the options with the least disruption. Each one is cheap to change.

| Decision | Chosen | Why | To change it |
|---|---|---|---|
| Namespace | `pegasus.<service>`. Legacy ids (`dataset_server`, `dataset-server`, `standalone-tokenizer`) are kept with `--legacy-ids`. | Already live: `ai_function_lib/ajmobile_utils.py`, the EC2 scripts and Drive `project_pegasus` all use it. Gideon's `void.*` names were never deployed. The manifest records them (`gideon_name`) for reference. | Rename `object_id` in the classes and the manifest. |
| Environment prefix | `PEGASUS_<NAME>`, falling back to `BECK_<NAME>`. `/etc/void/cluster.env` is optional and loaded only with `--cluster-env`. | Hosts set up for the gold standard keep working. Nothing depends on a file that no repository contains. | `common/config.py` (one function). |
| Topology | Multiplexed by default (one daemon, 127.0.0.1:5440). `--cluster --service <key>` gives one service per manifest port (9101-9137). `--node <role>` starts a node's services. `--ns` and `--nathost` are opt-in. | Matches how hosts run today, and makes Gideon's cluster layout available without a name server. | `cluster_manifest.json`. |
| Where the code lives | `ai-development`, new branch `version-3` (not merged into `version-2`) | `pegasus/` already lives there, and its scripts assume `/python`. A branch keeps `version-2` untouched until Andy reviews. | Merge or cherry-pick when ready. |
| Data root default | `~/pegasus_data` (Beck's was `~/beck_data`) | Matches the package name. Existing `BECK_DATA_ROOT` settings still apply. | `common/paths.py`. |

## 4. Architecture

```
pegasus/
  common/        config, paths (sandbox), serialization (@service_method), schema, errors, jobs, manifest,
                 preflight, pyro_service (base class: tier, requirements, min_vram_gb, health, describe)
  launcher/      serve.py (multiplexed | cluster, --node, --ns, --nathost), call.py
  model_setup_and_init/
                 tokenizer, token_counter, dataset_service, model_factory, pretraining, fine_tuning,
                 spot_finetune (new), pipeline (new), collate (shared EOS-safe collator)
  llm_database_stuff/  rag_service, vector_stores, embeddings, documents, postgres, sql_batch
  utilities/     21 services (time ... inference)
  tooling/       registry, policy, router (pegasus.tools), export, mcp_server   (new)
  cluster_manifest.json, ruff.toml, docs/, tests/
```

The service contract applies to every service:

* **Return values:** every public method is a `@service_method` and returns JSON or serpent-safe data.
* **Bytes:** arguments arrive as bytes, the serpent `{"data", "encoding"}` dict or base64, and are unwrapped with `unwrap_pyro_bytes`.
* **Paths:** every path goes through the data-root sandbox.
* **Errors:** ordinary exceptions with bracketed codes, so they survive Pyro5.
* **Introspection:** `health()` reports tier, node and missing dependencies; `describe()` returns signatures, JSON Schemas and risk levels.
* **Imports:** heavy libraries load inside the methods that need them, so a broker host imports every service with only Pyro5 installed. The test suite checks this.

## 5. Defects found and fixed

### Gideon's output

| # | Where | Problem | Effect | Fix |
|---|---|---|---|---|
| G1 | `datasets/` package | Named like Hugging Face `datasets`, and `service_launcher.py` puts the root first on `sys.path`. | Every dataset, pretraining and spot-tuning call fails to import `load_dataset`, `load_from_disk` or `Dataset`. | The package was not carried over; its code merged into DatasetService. |
| G2 | `pretrain_service.py` | Uses `os.cpu_count()` without `import os`. | NameError before training starts. | Not adopted as code (see the merged pretraining). |
| G3 | `pretrain_service.py` | Progress callback reads `self._jobs` on the callback object. | AttributeError on the first log line of any background job. | JobRunner progress reporting with a `report()` callable. |
| G4 | pretrain, spot | `warmup_ratio=` and `overwrite_output_dir=` | Both were removed in transformers 5 (checked on 5.24.1). | Integer `warmup_steps`; TrainConfig rejects unknown options. |
| G5 | pretrain | `DataCollatorForLanguageModeling` with pad == eos | Masks every EOS in packed data, so the model never learns to stop. | Shared `collate_causal`; a test shows the HF collator masking EOS and ours keeping it. |
| G6 | spot fine-tune | PEFT saves non-default adapters to `<dir>/<name>`, but the registry recorded `<dir>`. | `merge_and_export` and reloading saved adapters fail. | The real location is detected after saving (reproduced and tested). |
| G7 | RAG | FAISS reload with `allow_dangerous_deserialization=True` from a caller-chosen path | Pickle, so remote code execution for anyone who can reach the port. | JSON persistence under the sandbox. |
| G8 | scraper, vision `image_url` | No URL allowlist | The host can be used as a proxy into the LAN (SSRF). | Allowlist with per-hop redirect checks. |
| G9 | all services | Bind 0.0.0.0 by default, no path sandbox, `/python/...` paths created at instantiation | Unauthenticated RPC exposed to the network; any file readable or deletable. | 127.0.0.1 default with a warning banner; Beck's sandbox everywhere. |

Smaller issues:

* **Preset names:** overstated by 15-24%. They are renamed to real sizes, and the old names still resolve.
* **Marshal serializer:** dropped in favour of serpent plus `unwrap_pyro_bytes`.
* **No ln(V) initialisation gate:** Beck's gate applies to every model created.

### Beck's output

| # | Where | Problem | Fix |
|---|---|---|---|
| B1 | `FineTuningService.full_finetune` | Same EOS masking as G5 (DataCollatorForLanguageModeling with pad == eos). | `collate_causal`; EOS appended to each example. |
| B2 | `WebUtils` | Allowlist checked on the first URL only, while requests followed redirects silently. An allowlisted page that redirected elsewhere bypassed it. | `safe_get` follows redirects itself and checks every hop. The Authorization header is dropped on cross-host hops. |
| B3 | launcher | Aliases (`--legacy-ids`) got separate instances. | One shared instance, so state such as mounted datasets and loaded adapters is consistent. |

Also: `describe_image` ran without `no_grad`, and SIGTERM made Pyro5 wait 5 s on a deadlock timeout. Both are fixed; shutdown now takes 0.17 s.

## 6. Merge matrix: what came from where

| Domain | From Beck | From Gideon | Result |
|---|---|---|---|
| Core and wire | `@service_method`, `to_jsonable`, `unwrap_pyro_bytes`, path sandbox, health/describe, error codes | Manifest, optional cluster.env, node names, name server, NAT | `common/` plus `cluster_manifest.json`; marshal not required |
| Launcher | Multiplexed daemon, `call.py`, `--legacy-ids` | Per-service ports 9101-9115, node roles | Dual-mode `serve.py` (`--cluster`, `--node`, `--ns`, `--nathost`) |
| Tokenizers | `train_bpe`, `train_wordpiece`, `retrain_from`, token counter | Vocabulary aligned to a multiple of 64, OEM staging, fertility | `vocab_multiple=64`, `stage_oem_tokenizer`, `chars_per_token` |
| Datasets | Full DatasetService, packing, `-100` labels | Hub-sourced packing, `mount`/`get_batch` | `catalog:`/`hub:` sources (with a required `max_rows`) and a batch server |
| Model factory | `from_config` with the ln(V) gate, `tie_weights`, Andy's catalog, `recommend_vocab` | Llama presets (RMSNorm, RoPE, SwiGLU, GQA) | Presets with exact names; vocabulary warnings |
| Pretraining | `warmup_steps`, `plan()`, jobs, `collate_causal` | Scratch defaults, eval PPL, resume, sample generation, syllabus | Plus WSD, BPB, spike monitor, probes, readiness gate, cancel |
| Fine-tuning | Full, LoRA, QLoRA, merge | Spot fine-tuning | New SpotFineTuneService on the GPU tier |
| RAG | pgvector and memory stores, parameterised SQL, SQL batch | Indexer/retriever split, PDF indexing, persistence | `add_files`, `query` (context block), JSON persistence, `ingest_url` |
| Media and system | Files, system, web, video, inference; client-side mic and speaker | stt/tts/pulseaudio/stable_audio/vision separation, MFU estimate | Tiers (media/gpu/broker) and manifest nodes; `list_sinks`, `set_mute`, `metrics` |
| QA | Manifest, tests, ruff | End-to-end workflow | 177 tests, including CPU end-to-end; both environments run |

## 7. New capabilities (section 5 of the brief, and more)

1. **Dual-target tool exporter (write once, call anywhere).** `pegasus/tooling/`.
   * The registry introspects every `@service_method`: type hints become a JSON Schema, the docstring becomes the description, and the risk comes from the decorator or `policy.py`.
   * Exports:
     * `--format openai`: function definitions for Gemma 4 and FunctionGemma;
     * `--format mcp`: tools with `readOnlyHint`, `destructiveHint`, `idempotentHint` and `openWorldHint`;
     * `--format pylib`: a generated `ai_function_lib` module of JSON-returning functions.
   * `mcp_server.py` serves the tools to Claude over stdio. It was verified as a real subprocess: 35 tools listed, and calls returned structured results.
2. **Scratch-to-spot-tune pipeline.** `pegasus.pipeline`: tokenizer → packed dataset → model (ln(V) gate) → pretraining → readiness gate → spot tune with an A/B comparison.
   * `plan()` validates a spec and estimates the model without running anything.
   * `start()` runs the pipeline as a job with progress and cancellation.
   * Every step is written to `pipeline_report.json`.
   * When the gate is enforced and fails, the spot step is skipped with the reasons.
3. **Node-aware resource preflight.** `common/preflight.py` and `system.preflight`.
   * Memory estimates per workload (inference bf16/4-bit, LoRA, QLoRA, full training), with 20% headroom.
   * Failures return `[needs_gpu]`, `[insufficient_vram]` or `[insufficient_ram]` before anything loads.
   * Spot fine-tuning runs the preflight when it loads a base model.
   * The manifest tells whether a service belongs on the current node.
4. **Modern pretraining extensions:**
   * Warmup-Stable-Decay (`lr_scheduler_type="wsd"`, using transformers' `warmup_stable_decay`);
   * bits per byte next to perplexity;
   * gradient-norm and loss spike detection (running average, with non-finite values flagged);
   * completion probes with a repetition score and an SFT-readiness verdict (perplexity ≤ 20 by default, from Gideon's Module 6).
5. **Allowlisted web-to-RAG ingestion.** `rag.ingest_url` chains `WebUtils.fetch_clean_text` (allowlist, redirect checks, HTML to text) into the knowledge base with the source URL and title as metadata.
6. **Additions beyond the brief, for the agentic framework:**
   * a risk policy with a confirmation gate on all 14 destructive tools (AWS power and spend, `shell.run`, Postgres writes, `files.remove`, `rag.clear`, Harmony and Apple TV control);
   * `pegasus.tools`, one Pyro5 object an agent can list and call, which returns coded errors instead of raising so a model can correct itself;
   * job cancellation;
   * `health()` readiness by dependency.

## 8. Verification

| Check | Result |
|---|---|
| `ruff check pegasus` (E, F, W, B, I, line length 120) | clean |
| pytest, full stack (Python 3.12.16; torch 2.15 CPU, transformers 5.24.1, datasets 5.2, peft 0.22, trl 1.19, accelerate 1.16, Pyro5 5.17, mcp 2.3) | **177 passed** |
| pytest, broker stack (Python 3.14.4, Pyro5 + pytest only) | **166 passed, 6 skipped** (need torch, numpy, tokenizers or mcp) |
| Original 88 version-2 tests | all still pass (part of the 177) |
| Live: cluster-mode daemon, multiplexed daemon with `--legacy-ids`, `call.py --remote`, `pegasus.tools` over Pyro5 | pass |
| Live: MCP server as a stdio subprocess | 35 tools listed; `system__estimate_pretraining_time` returned 1.861 h for 54M params × 1.08B tokens |
| SIGTERM | exits in 0.17 s |
| `ai_function_lib/ajmobile_utils.py` and the `bin/` EC2 callers | still import and resolve |

**Scratch-to-spot-tune run (CPU, synthetic corpus):**

* **Setup:** 4,000 lines, a 362-token BPE vocabulary, 537 packed 128-token blocks (68,984 tokens), and a 0.78M-parameter 4-layer GQA Llama.
* **Initialisation:** loss 5.889 against ln V of 5.892.
* **Pretraining:** 300 steps with WSD. Eval loss went from 5.909 to 0.417 (perplexity 1.52, 0.148 bits per byte, no spikes).
* **Gate:** passed.
* **Spot tune:** prompt-completion training of an adapter. On text the base model knew, training loss went from 2.33 to 0.012, and the adapter answered the target sentence exactly where the base model looped.
* **Run time:** 390 s in total, 384 s of it pretraining.

**Limitation found (not a bug).** LoRA does not train embeddings. Text built from tokens the base model never saw in pretraining stays out of reach: here, capitalised "System ... Void" after an all-lowercase corpus left the loss at about 4.6. Spot tuning teaches format and phrasing, not vocabulary. If needed, a later option is `modules_to_save=["embed_tokens", "lm_head"]`.

**Not verified here (no GPU, no services on this host):**

* CUDA paths: bf16, 4-bit QLoRA, `paged_adamw_8bit`, VRAM preflight on real GPUs.
* Name-server registration against a running `pyro5-ns`.
* pgvector against a live PostgreSQL.
* Hub downloads and `datasets-server` with real redirects.
* Pocket-TTS, Whisper, PulseAudio, Stable Audio (`stable_audio_3`'s API is unconfirmed by all three AIs).
* Harmony, Apple TV, AWS and cameras.

Treat the first run of each on void-0 or void-media as the real test.

## 9. Findings and open decisions for Andy

1. **Port 9090:** it is Pyro5's default name-server port, and `ai-python/bin/claude-ai-client.py` (the SDK 2.x ClaudeServer) also defaults to 9090. Only `--ns` uses it here. Pick one owner.
2. **Vocabulary advice differs.** Andy's `vocab_guide.json` puts ~50M-parameter models at 4k-16k tokens; Gideon recommends 16k-32k. `model_factory.create` follows Andy's guide and *warns* (never refuses) outside it. The presets list both figures.
3. **Two Claude servers in ai-python** (`custom_libs/claude_server.py` on port 3082 and `bin/claude-ai-client.py` on 9090), from Beck's handoff. Still Andy's call.
4. **Should ai-python adopt `pegasus/`?** Still open. Version-3 adds no new dependencies to the core install (`requirements.txt` is still Pyro5, requests and psutil).
5. **Beck's two unpushed ai-python commits** (`c78366b`, `4c9640d`) exist only in Beck's cloud container. Jules's tests are also in Drive `claude-tests`.
6. **Hostname:** this host reports itself as `zeus`. The handoff said `mobile`. Worth checking, since the manifest maps zeus to the kiosk role.
7. **Credit:** `llm_configs.json` (the 1,920-row PostgreSQL parameter sweep) and `vocab_guide.json` are Andy's work. Both are kept intact and credited.

## 10. Deploying

```bash
cd /python && git fetch origin && git checkout version-3        # on a host whose /python is ai-development
pip install -r pegasus/requirements.txt                          # broker
pip install torch transformers datasets tokenizers accelerate peft trl   # GPU tier (see requirements-extras.txt)
export PEGASUS_DATA_ROOT=/python/data
python -m pytest pegasus/tests -q
python -m pegasus.launcher.serve --node broker --legacy-ids      # broker host
python -m pegasus.launcher.serve --cluster --service spot_finetune --host <private-ip>   # void-0, firewalled
python -m pegasus.tooling.mcp_server --remote 127.0.0.1:5440     # Claude
```

Lineage of every file: `pegasus/docs/MERGE_MANIFEST.csv` (21 Gideon files, 46 Beck files, 275 legacy files).
Follow-up work for Jira: `pegasus/docs/jira_followups.csv`.
