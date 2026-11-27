"""PretrainingService: train a model from scratch on a tokenized dataset.

Consolidates models/trainer_module.py and train_new_model, their copies in
models_v0, latest.models-backup, model_builder, v0_model_builder, models_,
archived/models, _make_model/{_trainer_module.py, model_trainer_obj.py,
train_new_model}, _make_model/archived/new_model_trainer_part1.py and the
manual loop in manual_llm_training_loop/_wDataLoader.

Fixed on the way:

* ``new_training_arguments`` hard-coded ``use_cpu=True``, so the GPU was never
  used; it is now chosen from the hardware (override with ``use_cpu``).
* It also set ``learning_rate=-1`` as the default and
  ``load_best_model_at_end=True`` with ``save_strategy="no"``, which makes
  ``Trainer`` raise; the arguments are now consistent.
* ``modelTrainer_using_dataload`` accepted logging_steps and save_steps and
  ignored them.
* train_new_model computed ``max_steps`` with batch size 2 and then trained
  with 4, and its cache path was missing the ``f`` of an f-string.
* _wDataLoader trained a masked LM with labels equal to input_ids and no
  masking, so the loss was trivial; MLM is not part of this service.

After reading Gideon's refactoring notes (team_gemini/gideons_gold_standard),
Beck checked his diagnosis of the old runs against the scripts and adopted
the parts that applied:

* Scratch-pretraining defaults instead of fine-tuning ones: learning rate
  3e-4 (the old runs used 2e-5 / 5e-5 on random weights), 5% warmup, cosine
  decay, weight decay 0.1, gradient clipping 1.0, TF32 and fused AdamW on CUDA.
* One ``trainer.train()`` over the whole dataset. _make_model/archived/_model.py
  called it once per shard, which restarted the optimizer and LR schedule.
* Token budget visible up front: ``plan`` reports tokens per step and, with
  ``num_parameters``, the ~20 tokens/parameter Chinchilla budget. The old
  runs trained 10 to 100 steps at batch size 1 (about 20K to 200K tokens).
* Initial eval loss is compared with ln(vocab size) and perplexity is
  reported after training.
* Long runs go through ``start_pretrain_job`` / ``job_status`` so a Pyro5
  client does not hold a connection for hours; ``resume_from_checkpoint``.
* Packed datasets (DatasetService.build_packed_dataset) are supported. Their
  labels keep the EOS separators: DataCollatorForLanguageModeling would mask
  them when pad_token == eos_token, and the model would never learn to stop.


Merged with Gideon's pretraining syllabus (Luther, 2026-11-27):

* ``lr_scheduler_type="wsd"``: Warmup-Stable-Decay. The learning rate holds
  after warmup and anneals only over the last ``decay_fraction`` of steps,
  so a run can be extended and a checkpoint annealed whenever it is needed.
* Bits per byte (BPB) next to perplexity: loss in bits per UTF-8 byte of the
  evaluation text, comparable across tokenizers with different vocabularies.
* Gradient-norm and loss spike warnings: every logged step is compared with a
  running average; spikes are reported in the job's progress and the result.
* SFT readiness: fixed completion probes after training, a repetition score
  (distinct bigrams) and a perplexity gate (``readiness_ppl``, Gideon's
  "PPL < 15-20 on in-domain text" boundary, default 20).
* Background jobs report progress (step, loss, grad norm, learning rate) and
  can be cancelled with ``cancel_job``.

Gideon's own service was not adopted as code: it passed ``warmup_ratio`` and
``overwrite_output_dir`` (both removed in transformers 5), used ``os``
without importing it, and its progress callback crashed on its first log.

Author: Beck (Claude, Claude Code), 2026-11-26.
"""

from __future__ import annotations

import dataclasses
import json
import math
import time
from typing import Callable

from pegasus.common import BeckService, expose, paths, service_method
from pegasus.common.jobs import JobRunner

from .collate import collate_causal  # noqa: F401  (re-exported: older code imports it from here)

SCHEDULER_ALIASES = {"wsd": "warmup_stable_decay"}
DEFAULT_PROBES = ("Once upon a time", "The capital of France is", "In the morning, she")


@dataclasses.dataclass
class TrainConfig:
    learning_rate: float = 3e-4  # scratch pretraining; use ~2e-5 only when continuing a trained model
    per_device_train_batch_size: int = 4
    per_device_eval_batch_size: int = 8
    gradient_accumulation_steps: int = 4
    max_seq_length: int = 512
    max_steps: int = 0  # 0 = derive from the dataset's token count (one pass)
    num_train_epochs: float = 1.0
    warmup_ratio: float = 0.05  # converted to integer warmup_steps (transformers 5 removed warmup_ratio)
    lr_scheduler_type: str = "cosine"  # or "wsd" (warmup-stable-decay), "linear", "constant_with_warmup", ...
    decay_fraction: float = 0.2  # wsd: share of steps spent annealing at the end
    min_lr_ratio: float = 0.0  # wsd: final learning rate as a fraction of the peak
    weight_decay: float = 0.1
    max_grad_norm: float = 1.0
    logging_steps: int = 10
    eval_steps: int = 1000
    save_steps: int = 1000
    save_total_limit: int = 2
    eval_fraction: float = 0.1
    seed: int = 42
    bf16: bool | None = None  # None = auto
    use_cpu: bool | None = None  # None = auto
    gradient_checkpointing: bool = False
    resume_from_checkpoint: bool | str | None = None
    sample_prompt: str | None = "Once upon a time"
    spike_factor: float = 4.0  # warn when grad_norm exceeds this multiple of its running average
    bpb_sample_blocks: int = 64  # eval blocks decoded to measure bytes per token
    readiness_ppl: float = 20.0  # eval perplexity at or below which the model is considered SFT-ready
    probe_prompts: list[str] | None = None  # completion probes (default: DEFAULT_PROBES)

    @classmethod
    def from_dict(cls, values: dict | None) -> "TrainConfig":
        values = values or {}
        unknown = set(values) - {f.name for f in dataclasses.fields(cls)}
        if unknown:
            raise ValueError(f"[bad_argument] unknown training options: {sorted(unknown)}")
        cfg = cls(**values)
        if not 0 <= cfg.warmup_ratio < 1 or not 0 < cfg.decay_fraction <= 1:
            raise ValueError("[bad_argument] warmup_ratio must be in [0, 1) and decay_fraction in (0, 1]")
        return cfg


def tokens_per_step(cfg: TrainConfig, world_size: int = 1) -> int:
    return cfg.max_seq_length * cfg.per_device_train_batch_size * cfg.gradient_accumulation_steps * max(1, world_size)


def compute_max_steps(total_tokens: int, cfg: TrainConfig, world_size: int = 1) -> int:
    """One pass over the tokens: tokens / (seq_len * batch * accumulation * devices)."""
    per_step = tokens_per_step(cfg, world_size)
    return max(1, math.ceil(total_tokens * cfg.num_train_epochs / per_step))


def scheduler_settings(cfg: TrainConfig, max_steps: int) -> dict:
    """lr_scheduler_type, warmup_steps and lr_scheduler_kwargs for TrainingArguments."""
    kind = SCHEDULER_ALIASES.get(cfg.lr_scheduler_type, cfg.lr_scheduler_type)
    out = {"lr_scheduler_type": kind, "warmup_steps": math.ceil(cfg.warmup_ratio * max_steps)}
    if kind == "warmup_stable_decay":
        decay = max(1, math.ceil(cfg.decay_fraction * max_steps))
        decay = min(decay, max(1, max_steps - out["warmup_steps"]))
        out["lr_scheduler_kwargs"] = {"num_decay_steps": decay, "min_lr_ratio": cfg.min_lr_ratio}
    return out


def build_training_arguments(output_dir: str, cfg: TrainConfig, max_steps: int, has_eval: bool):
    import torch
    from transformers import TrainingArguments

    cuda = torch.cuda.is_available()
    use_cpu = (not cuda) if cfg.use_cpu is None else cfg.use_cpu
    bf16 = (cuda and torch.cuda.is_bf16_supported()) if cfg.bf16 is None else cfg.bf16
    if cuda and not use_cpu:
        torch.backends.cuda.matmul.allow_tf32 = True
        torch.backends.cudnn.allow_tf32 = True
    strategy = "steps" if has_eval else "no"
    return TrainingArguments(
        output_dir=output_dir,
        max_steps=max_steps,
        learning_rate=cfg.learning_rate,
        per_device_train_batch_size=cfg.per_device_train_batch_size,
        per_device_eval_batch_size=cfg.per_device_eval_batch_size,
        gradient_accumulation_steps=cfg.gradient_accumulation_steps,
        # integer steps work on transformers 4.x and 5.x (5.x removed warmup_ratio)
        **scheduler_settings(cfg, max_steps),
        optim="adamw_torch_fused" if cuda and not use_cpu else "adamw_torch",
        weight_decay=cfg.weight_decay,
        max_grad_norm=cfg.max_grad_norm,
        logging_steps=cfg.logging_steps,
        logging_first_step=True,
        eval_strategy=strategy,
        eval_steps=cfg.eval_steps if has_eval else None,
        save_strategy=strategy if has_eval else "steps",
        save_steps=cfg.save_steps,
        save_total_limit=cfg.save_total_limit,
        load_best_model_at_end=has_eval,
        metric_for_best_model="eval_loss" if has_eval else None,
        bf16=bf16,
        use_cpu=use_cpu,
        seed=cfg.seed,
        gradient_checkpointing=cfg.gradient_checkpointing,
        remove_unused_columns=False,
        report_to="none",
        log_level="error",
    )


# ---- telemetry (pure functions, unit-tested without torch) ----------------------------------------
class SpikeMonitor:
    """Running averages of grad norm and loss; flags values far above the average."""

    def __init__(self, factor: float = 4.0, warmup_logs: int = 3, alpha: float = 0.1) -> None:
        self.factor, self.warmup_logs, self.alpha = factor, warmup_logs, alpha
        self.avg: dict[str, float] = {}
        self.seen: dict[str, int] = {}
        self.spikes: list[dict] = []

    def update(self, step: int, **values: float) -> list[dict]:
        new = []
        for key, value in values.items():
            if value is None or not math.isfinite(value):
                if value is not None:
                    new.append({"step": step, "metric": key, "value": None, "average": self.avg.get(key),
                                "kind": "non_finite"})
                continue
            n = self.seen.get(key, 0)
            avg = self.avg.get(key)
            if avg is not None and n >= self.warmup_logs and value > self.factor * avg:
                new.append({"step": step, "metric": key, "value": round(value, 4), "average": round(avg, 4),
                            "kind": "spike"})
            self.avg[key] = value if avg is None else (1 - self.alpha) * avg + self.alpha * value
            self.seen[key] = n + 1
        self.spikes.extend(new)
        return new


def bits_per_byte(loss_nats_per_token: float, bytes_per_token: float) -> float | None:
    """Cross-entropy in bits per UTF-8 byte: (loss / ln 2) / (bytes per token)."""
    if not bytes_per_token or not math.isfinite(loss_nats_per_token):
        return None
    return round(loss_nats_per_token / math.log(2) / bytes_per_token, 4)


def bytes_per_token(tokenizer, rows, max_rows: int = 64) -> float | None:
    """UTF-8 bytes per token over the first rows of a tokenized dataset (pads excluded)."""
    tokens = nbytes = 0
    for i, row in enumerate(rows):
        if i >= max_rows:
            break
        ids = list(row["input_ids"])
        if "attention_mask" in row:
            ids = [t for t, m in zip(ids, row["attention_mask"], strict=True) if m]
        tokens += len(ids)
        nbytes += len(tokenizer.decode(ids, skip_special_tokens=False).encode("utf-8"))
    return round(nbytes / tokens, 4) if tokens else None


def distinct_ratio(texts: list[str], n: int = 2) -> float:
    """Share of distinct word n-grams across samples (1.0 = no repetition; looping text scores low)."""
    grams = []
    for t in texts:
        words = t.split()
        grams.extend(tuple(words[i:i + n]) for i in range(len(words) - n + 1))
    return round(len(set(grams)) / len(grams), 4) if grams else 0.0


def readiness(eval_perplexity: float | None, completions: list[str], ppl_threshold: float = 20.0,
              min_distinct: float = 0.5) -> dict:
    """SFT-readiness gate: perplexity at or below the threshold and completions that are not loops."""
    distinct = distinct_ratio(completions)
    reasons = []
    if eval_perplexity is None:
        reasons.append("no evaluation perplexity (eval_fraction was 0)")
    elif eval_perplexity > ppl_threshold:
        reasons.append(f"eval perplexity {eval_perplexity} is above {ppl_threshold}")
    if not any(c.strip() for c in completions):
        reasons.append("probes produced no text")
    elif distinct < min_distinct:
        reasons.append(f"probe completions repeat themselves (distinct bigrams {distinct} < {min_distinct})")
    return {"ready": not reasons, "eval_perplexity": eval_perplexity, "ppl_threshold": ppl_threshold,
            "distinct_bigrams": distinct, "reasons": reasons}


def _telemetry_callback(monitor: SpikeMonitor, report: Callable | None):
    from transformers import TrainerCallback

    class Telemetry(TrainerCallback):
        def on_log(self, args, state, control, logs=None, **kwargs):
            logs = logs or {}
            spikes = monitor.update(state.global_step, grad_norm=logs.get("grad_norm"), loss=logs.get("loss"))
            if report is not None:
                cancel = report(step=state.global_step, max_steps=state.max_steps,
                                **{k: logs[k] for k in ("loss", "grad_norm", "learning_rate", "eval_loss")
                                   if k in logs}, spikes=len(monitor.spikes),
                                **({"last_spike": spikes[-1]} if spikes else {}))
                if cancel:
                    control.should_training_stop = True
            return control

    return Telemetry()


def generate_probes(model, tok, prompts, max_new_tokens: int = 40) -> list[dict]:
    import torch

    out = []
    model.eval()
    for prompt in prompts:
        enc = tok(prompt, return_tensors="pt").to(model.device)
        with torch.no_grad():
            gen = model.generate(**enc, max_new_tokens=max_new_tokens, do_sample=True, temperature=0.7,
                                 top_p=0.95, pad_token_id=tok.pad_token_id)
        out.append({"prompt": prompt,
                    "completion": tok.decode(gen[0][enc["input_ids"].shape[1]:], skip_special_tokens=True)})
    return out


@expose
class PretrainingService(BeckService):
    object_id = "pegasus.pretraining"
    tier = "gpu"
    requirements = ("torch", "transformers", "datasets")

    def __init__(self) -> None:
        super().__init__()
        self._jobs = JobRunner(max_concurrent=1)

    @service_method(risk="read")
    def plan(self, total_tokens: int, config: dict | None = None, world_size: int = 1,
             num_parameters: int = 0) -> dict:
        """Steps and tokens per step for a token budget, before committing to a run.

        With num_parameters, also reports the ~20 tokens/parameter
        (Chinchilla) budget and how far total_tokens is from it.
        """
        cfg = TrainConfig.from_dict(config)
        steps = compute_max_steps(total_tokens, cfg, world_size)
        out = {"max_steps": steps, "tokens_per_step": tokens_per_step(cfg, world_size),
               "schedule": scheduler_settings(cfg, steps), "config": dataclasses.asdict(cfg)}
        if num_parameters:
            out["chinchilla_tokens"] = 20 * num_parameters
            out["fraction_of_chinchilla"] = round(total_tokens / (20 * num_parameters), 4)
        return out

    @service_method(risk="write")
    def start_pretrain_job(self, model_dir: str, dataset_dir: str, output_dir: str | None = None,
                           config: dict | None = None) -> dict:
        """Run pretrain() in the background; poll job_status(job_id), stop with cancel_job(job_id)."""
        TrainConfig.from_dict(config)  # reject bad options now, not inside the job
        return self._jobs.start("pretrain",
                                lambda report: self.pretrain(model_dir, dataset_dir, output_dir, config, report),
                                with_progress=True)

    @service_method(risk="read")
    def job_status(self, job_id: str) -> dict:
        """Status, live progress (step, loss, grad norm, spikes) and, when finished, the result."""
        return self._jobs.status(job_id)

    @service_method(risk="write")
    def cancel_job(self, job_id: str) -> dict:
        """Stop a running pretraining job at its next logging step (the model trained so far is saved)."""
        return self._jobs.cancel(job_id)

    @service_method(risk="read")
    def list_jobs(self) -> list[dict]:
        return self._jobs.list()

    @service_method(risk="read")
    def probe(self, model_dir: str, prompts: list[str] | None = None, max_new_tokens: int = 40,
              eval_perplexity: float | None = None, ppl_threshold: float = 20.0) -> dict:
        """Completion probes on a saved checkpoint plus the SFT-readiness verdict."""
        from transformers import AutoModelForCausalLM, AutoTokenizer

        ref = paths.model_ref(model_dir)
        tok = AutoTokenizer.from_pretrained(ref)
        if tok.pad_token is None:
            tok.pad_token = tok.eos_token
        model = AutoModelForCausalLM.from_pretrained(ref)
        samples = generate_probes(model, tok, prompts or list(DEFAULT_PROBES), max_new_tokens)
        return {"model": model_dir, "probes": samples,
                "readiness": readiness(eval_perplexity, [s["completion"] for s in samples], ppl_threshold)}

    @service_method(risk="write")
    def pretrain(self, model_dir: str, dataset_dir: str, output_dir: str | None = None,
                 config: dict | None = None, _report: Callable | None = None) -> dict:
        """Causal-LM pretraining on a dataset from DatasetService.build_packed_dataset (preferred) or tokenize_saved.

        The model directory must contain the tokenizer (ModelFactory.create
        saves both). Writes checkpoints and the final model to output_dir
        (default: model_dir) and returns the training metrics, spike
        warnings, bits per byte, completion probes and SFT readiness.
        """
        import torch
        from datasets import load_from_disk
        from transformers import AutoModelForCausalLM, AutoTokenizer, Trainer

        cfg = TrainConfig.from_dict(config)
        ref = paths.model_ref(model_dir)
        out = str(paths.ensure_dir(output_dir or model_dir))
        tok = AutoTokenizer.from_pretrained(ref)
        if tok.pad_token is None:
            tok.pad_token = tok.eos_token
        ds = load_from_disk(str(paths.resolve(dataset_dir, must_exist=True)))
        keep = [c for c in ("input_ids", "attention_mask", "labels") if c in ds.column_names]
        ds = ds.select_columns(keep)
        split = ds.train_test_split(test_size=cfg.eval_fraction, seed=cfg.seed) if cfg.eval_fraction > 0 else None
        train_ds, eval_ds = (split["train"], split["test"]) if split else (ds, None)

        world = torch.cuda.device_count() if torch.cuda.is_available() else 1
        if cfg.max_steps:
            steps = cfg.max_steps
        else:
            tokens = sum(sum(m) for m in train_ds["attention_mask"]) if "attention_mask" in keep \
                else sum(len(x) for x in train_ds["input_ids"])
            steps = compute_max_steps(int(tokens), cfg, world)

        model = AutoModelForCausalLM.from_pretrained(ref)
        if len(tok) != model.get_input_embeddings().num_embeddings:
            model.resize_token_embeddings(len(tok), mean_resizing=False)
        monitor = SpikeMonitor(cfg.spike_factor)
        trainer = Trainer(
            model=model,
            args=build_training_arguments(out, cfg, steps, eval_ds is not None),
            train_dataset=train_ds,
            eval_dataset=eval_ds,
            data_collator=lambda feats: collate_causal(feats, tok.pad_token_id),
            processing_class=tok,
            callbacks=[_telemetry_callback(monitor, _report)],
        )
        ln_vocab = math.log(len(tok))
        metrics: dict = {"ln_vocab": round(ln_vocab, 4), "schedule": scheduler_settings(cfg, steps)}
        if eval_ds is not None:
            first = trainer.evaluate()["eval_loss"]
            if not math.isfinite(first):
                raise RuntimeError(f"[bad_init] initial eval loss is {first}")
            metrics["initial_eval_loss"] = round(first, 4)
        t0 = time.time()
        result = trainer.train(resume_from_checkpoint=cfg.resume_from_checkpoint)
        metrics.update(result.metrics)
        perplexity = None
        if eval_ds is not None:
            final = trainer.evaluate()
            metrics.update(final)
            perplexity = round(math.exp(min(final["eval_loss"], 50)), 3)
            metrics["eval_perplexity"] = perplexity
            bpt = bytes_per_token(tok, eval_ds, cfg.bpb_sample_blocks)
            metrics["eval_bytes_per_token"] = bpt
            metrics["eval_bits_per_byte"] = bits_per_byte(final["eval_loss"], bpt)
        trainer.save_model(out)
        tok.save_pretrained(out)
        sample = None
        if cfg.sample_prompt:
            sample = generate_probes(trainer.model, tok, [cfg.sample_prompt])[0]["completion"]
        probes = generate_probes(trainer.model, tok, cfg.probe_prompts or list(DEFAULT_PROBES))
        ready = readiness(perplexity, [p["completion"] for p in probes], cfg.readiness_ppl)
        summary = {**metrics, "sample": sample, "spikes": monitor.spikes, "probes": probes, "readiness": ready,
                   "stopped_early": int(result.global_step) < steps}
        with open(f"{out}/pegasus_training_metrics.json", "w") as fh:
            json.dump(summary, fh, indent=2, default=str)
        return {"output_dir": out, "max_steps": steps, "global_step": int(result.global_step), "metrics": metrics,
                "sample": sample, "spikes": monitor.spikes, "probes": probes, "readiness": ready,
                "seconds": round(time.time() - t0, 1)}
