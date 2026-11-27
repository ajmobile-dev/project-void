"""PipelineService: scratch-to-spot-tune in one call.

Chains the services in the order both predecessors documented by hand
(Gideon's first_scratch_pretrain_workflow, Beck's README walk-through):

    tokenizer  -> TokenizerService.train_bpe (or reuse an existing tokenizer)
    dataset    -> DatasetService.build_packed_dataset (dense EOS-delimited blocks)
    model      -> ModelFactory.create (preset or sizes; refuses a bad init: loss must start near ln V)
    pretrain   -> PretrainingService.pretrain (one train() call, WSD or cosine, spike telemetry, BPB)
    gate       -> SFT readiness: eval perplexity threshold + completion probes that do not loop
    spot       -> SpotFineTuneService.spot_finetune on the pretrained checkpoint, then an A/B comparison

Every step's result goes into ``<workdir>/pipeline_report.json`` as it
finishes, so a failed or cancelled run shows exactly where it stopped.
When the gate fails and ``gate.enforce`` is true (default), the spot step is
skipped and the run ends with status "gate_failed"; set it to false to
spot-tune anyway (for smoke tests on tiny models).

Spec (all paths relative to the data root):

    {"workdir": "pipelines/tiny1",
     "corpus": "corpus/my_texts",                          # text files or a directory
     "tokenizer": {"vocab_size": 8000} | {"existing": "tok_32k"},
     "dataset": {"block_size": 512},
     "model": {"preset": "llama-26m"} | {"hidden_size": 256, "num_layers": 4, "num_heads": 4, "kv_heads": 2},
     "pretrain": {"max_steps": 2000, "lr_scheduler_type": "wsd", ...},   # TrainConfig options
     "gate": {"ppl_threshold": 20, "enforce": true},
     "spot": {"samples": [...], "adapter_name": "persona_v1", "max_steps": 15}}   # optional

Author: Luther (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

import json
import time
from typing import Callable

from pegasus.common import BeckService, expose, paths, service_method
from pegasus.common.errors import error
from pegasus.common.jobs import JobRunner

from .pretraining import TrainConfig, readiness

SPEC_KEYS = {"workdir", "corpus", "tokenizer", "dataset", "model", "pretrain", "gate", "spot"}
STEPS = ("tokenizer", "dataset", "model", "pretrain", "gate", "spot")


def validate_spec(spec: dict) -> dict:
    """Check a pipeline spec without running anything; returns the normalised spec."""
    if not isinstance(spec, dict):
        raise error("bad_argument", "spec must be an object")
    unknown = set(spec) - SPEC_KEYS
    if unknown:
        raise error("bad_argument", f"unknown spec keys {sorted(unknown)}; allowed: {sorted(SPEC_KEYS)}")
    out = {k: (dict(spec.get(k) or {}) if k not in ("workdir", "corpus") else spec.get(k)) for k in SPEC_KEYS}
    if not out["workdir"]:
        raise error("bad_argument", "spec.workdir is required")
    if "existing" not in out["tokenizer"] and not out["corpus"]:
        raise error("bad_argument", "spec.corpus is required unless tokenizer.existing is given")
    if not out["corpus"]:
        raise error("bad_argument", "spec.corpus is required to build the pretraining dataset")
    TrainConfig.from_dict(out["pretrain"])
    spot = out["spot"]
    if spot and not spot.get("samples"):
        raise error("bad_argument", "spec.spot.samples is required when spec.spot is given")
    return out


@expose
class PipelineService(BeckService):
    object_id = "pegasus.pipeline"
    tier = "gpu"
    requirements = ("torch", "transformers", "datasets", "tokenizers", "peft", "trl", "accelerate")

    def __init__(self, services: dict | None = None) -> None:
        super().__init__()
        self._services = services or {}
        self._jobs = JobRunner(max_concurrent=1)

    def _svc(self, name: str):
        if name not in self._services:
            from .dataset_service import DatasetService
            from .model_factory import ModelFactory
            from .pretraining import PretrainingService
            from .spot_finetune import SpotFineTuneService
            from .tokenizer_service import TokenizerService

            cls = {"tokenizer": TokenizerService, "datasets": DatasetService, "model_factory": ModelFactory,
                   "pretraining": PretrainingService, "spot": SpotFineTuneService}[name]
            self._services[name] = cls()
        return self._services[name]

    @service_method(risk="read")
    def plan(self, spec: dict) -> dict:
        """Validate a pipeline spec and list the steps it would run (nothing is created)."""
        s = validate_spec(spec)
        steps = [st for st in STEPS if st != "spot" or s["spot"]]
        out = {"workdir": s["workdir"], "steps": steps,
               "pretrain_config": TrainConfig.from_dict(s["pretrain"]).__dict__}
        if s["model"].get("preset"):
            from .model_factory import ModelFactory

            vocab = s["tokenizer"].get("vocab_size", 32_000)
            rows = {r["preset"]: r for r in ModelFactory().list_presets(vocab)}
            from .model_factory import PRESET_ALIASES

            key = PRESET_ALIASES.get(s["model"]["preset"], s["model"]["preset"])
            if key not in rows:
                raise error("bad_argument", f"unknown preset {s['model']['preset']!r}")
            out["model_estimate"] = rows[key]
        return out

    @service_method(risk="write")
    def run(self, spec: dict, _report: Callable | None = None) -> dict:
        """Run the whole pipeline synchronously (use start() for anything longer than a smoke test)."""
        s = validate_spec(spec)
        work = paths.ensure_dir(s["workdir"])
        rel = s["workdir"].rstrip("/")
        report: dict = {"spec": s, "status": "running", "started_at": time.time(), "steps": {}}

        def save() -> None:
            with open(work / "pipeline_report.json", "w", encoding="utf-8") as fh:
                json.dump(report, fh, indent=2, default=str)

        def step(name: str, fn: Callable) -> dict:
            if _report is not None and _report(step=name, status="running"):
                raise error("gate_failed", "cancelled")
            t0 = time.time()
            try:
                result = fn()
            except Exception as exc:
                report["steps"][name] = {"ok": False, "error": f"{type(exc).__name__}: {exc}",
                                         "seconds": round(time.time() - t0, 3)}
                report["status"] = "failed"
                report["failed_step"] = name
                save()
                raise
            report["steps"][name] = {"ok": True, "result": result, "seconds": round(time.time() - t0, 3)}
            save()
            return result

        # 1. tokenizer
        tok_cfg = dict(s["tokenizer"])
        if "existing" in tok_cfg:
            tok_dir = tok_cfg["existing"]
            step("tokenizer", lambda: self._svc("tokenizer").inspect(tok_dir))
        else:
            tok_dir = f"{rel}/tokenizer"
            step("tokenizer", lambda: self._svc("tokenizer").train_bpe(s["corpus"], tok_dir, **tok_cfg))
        # 2. packed dataset
        ds_dir = f"{rel}/packed"
        step("dataset", lambda: self._svc("datasets").build_packed_dataset(s["corpus"], ds_dir, tokenizer=tok_dir,
                                                                             **s["dataset"]))
        # 3. model with the ln(V) gate
        init_dir = f"{rel}/model_init"
        step("model", lambda: self._svc("model_factory").create(init_dir, tok_dir, **s["model"]))
        # 4. pretraining
        run_dir = f"{rel}/pretrained"
        pre = step("pretrain", lambda: self._svc("pretraining").pretrain(init_dir, ds_dir, run_dir, s["pretrain"],
                                                                         _report))
        # 5. SFT-readiness gate
        gate_cfg = {"ppl_threshold": 20.0, "min_distinct": 0.5, "enforce": True, **s["gate"]}
        verdict = step("gate", lambda: readiness(pre["metrics"].get("eval_perplexity"),
                                                 [p["completion"] for p in pre["probes"]],
                                                 gate_cfg["ppl_threshold"], gate_cfg["min_distinct"]))
        report["checkpoint"] = run_dir
        # 6. spot fine-tune
        if s["spot"]:
            if not verdict["ready"] and gate_cfg["enforce"]:
                report["status"] = "gate_failed"
                report["steps"]["spot"] = {"ok": False, "skipped": True, "reason": verdict["reasons"]}
                report["finished_at"] = time.time()
                save()
                return report
            spot_cfg = dict(s["spot"])
            samples = spot_cfg.pop("samples")
            adapter = spot_cfg.pop("adapter_name", "pipeline_adapter")
            probe = spot_cfg.pop("probe_prompt", None) or (samples[0].get("prompt") if isinstance(samples[0], dict)
                                                           else None) or "Hello"

            def spot() -> dict:
                svc = self._svc("spot")
                svc.load_base_model(run_dir)
                trained = svc.spot_finetune(samples, adapter, **spot_cfg)
                return {**trained, "ab_test": svc.compare(probe, adapter, max_new_tokens=24)}

            step("spot", spot)
        report["status"] = "completed" if verdict["ready"] else "completed_gate_not_met"
        report["finished_at"] = time.time()
        save()
        return report

    @service_method(risk="write")
    def start(self, spec: dict) -> dict:
        """run() as a background job; poll job_status(job_id), stop with cancel_job(job_id)."""
        validate_spec(spec)
        return self._jobs.start("pipeline", lambda report: self.run(spec, report), with_progress=True)

    @service_method(risk="read")
    def job_status(self, job_id: str) -> dict:
        return self._jobs.status(job_id)

    @service_method(risk="write")
    def cancel_job(self, job_id: str) -> dict:
        return self._jobs.cancel(job_id)

    @service_method(risk="read")
    def report(self, workdir: str) -> dict:
        """The saved pipeline_report.json of an earlier run."""
        with open(paths.resolve(workdir, must_exist=True) / "pipeline_report.json", encoding="utf-8") as fh:
            return json.load(fh)
