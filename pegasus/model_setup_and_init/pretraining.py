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

Author: Beck (Claude, Claude Code), 2026-11-26.
"""

from __future__ import annotations

import dataclasses
import json
import math
import time

from pegasus.common import BeckService, expose, paths, service_method
from pegasus.common.jobs import JobRunner


@dataclasses.dataclass
class TrainConfig:
    learning_rate: float = 3e-4  # scratch pretraining; use ~2e-5 only when continuing a trained model
    per_device_train_batch_size: int = 4
    per_device_eval_batch_size: int = 8
    gradient_accumulation_steps: int = 4
    max_seq_length: int = 512
    max_steps: int = 0  # 0 = derive from the dataset's token count (one pass)
    num_train_epochs: float = 1.0
    warmup_ratio: float = 0.05
    lr_scheduler_type: str = "cosine"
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

    @classmethod
    def from_dict(cls, values: dict | None) -> "TrainConfig":
        values = values or {}
        unknown = set(values) - {f.name for f in dataclasses.fields(cls)}
        if unknown:
            raise ValueError(f"[bad_argument] unknown training options: {sorted(unknown)}")
        return cls(**values)


def tokens_per_step(cfg: TrainConfig, world_size: int = 1) -> int:
    return cfg.max_seq_length * cfg.per_device_train_batch_size * cfg.gradient_accumulation_steps * max(1, world_size)


def compute_max_steps(total_tokens: int, cfg: TrainConfig, world_size: int = 1) -> int:
    """One pass over the tokens: tokens / (seq_len * batch * accumulation * devices)."""
    per_step = tokens_per_step(cfg, world_size)
    return max(1, math.ceil(total_tokens * cfg.num_train_epochs / per_step))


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
        warmup_steps=math.ceil(cfg.warmup_ratio * max_steps),
        lr_scheduler_type=cfg.lr_scheduler_type,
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


def collate_causal(features: list[dict], pad_id: int) -> dict:
    """Pad a batch; labels default to input_ids and padding is masked with -100.

    Unlike DataCollatorForLanguageModeling this never masks real tokens that
    happen to equal the pad id (EOS separators in packed data).
    """
    import torch

    width = max(len(f["input_ids"]) for f in features)
    ids, mask, labels = [], [], []
    for f in features:
        seq = list(f["input_ids"])
        am = list(f["attention_mask"]) if "attention_mask" in f else [1] * len(seq)
        lab = list(f["labels"]) if "labels" in f else [t if m else -100 for t, m in zip(seq, am, strict=True)]
        pad = width - len(seq)
        ids.append(seq + [pad_id] * pad)
        mask.append(am + [0] * pad)
        labels.append(lab + [-100] * pad)
    return {"input_ids": torch.tensor(ids), "attention_mask": torch.tensor(mask), "labels": torch.tensor(labels)}


@expose
class PretrainingService(BeckService):
    object_id = "pegasus.pretraining"

    def __init__(self) -> None:
        super().__init__()
        self._jobs = JobRunner(max_concurrent=1)

    @service_method
    def plan(self, total_tokens: int, config: dict | None = None, world_size: int = 1,
             num_parameters: int = 0) -> dict:
        """Steps and tokens per step for a token budget, before committing to a run.

        With num_parameters, also reports the ~20 tokens/parameter
        (Chinchilla) budget and how far total_tokens is from it.
        """
        cfg = TrainConfig.from_dict(config)
        steps = compute_max_steps(total_tokens, cfg, world_size)
        out = {"max_steps": steps, "tokens_per_step": tokens_per_step(cfg, world_size),
               "config": dataclasses.asdict(cfg)}
        if num_parameters:
            out["chinchilla_tokens"] = 20 * num_parameters
            out["fraction_of_chinchilla"] = round(total_tokens / (20 * num_parameters), 4)
        return out

    @service_method
    def start_pretrain_job(self, model_dir: str, dataset_dir: str, output_dir: str | None = None,
                           config: dict | None = None) -> dict:
        """Run pretrain() in the background; poll job_status(job_id)."""
        return self._jobs.start("pretrain", lambda: self.pretrain(model_dir, dataset_dir, output_dir, config))

    @service_method
    def job_status(self, job_id: str) -> dict:
        return self._jobs.status(job_id)

    @service_method
    def list_jobs(self) -> list[dict]:
        return self._jobs.list()

    @service_method
    def pretrain(self, model_dir: str, dataset_dir: str, output_dir: str | None = None,
                 config: dict | None = None) -> dict:
        """Causal-LM pretraining on a dataset from DatasetService.build_packed_dataset (preferred) or tokenize_saved.

        The model directory must contain the tokenizer (ModelFactory.create
        saves both). Writes checkpoints and the final model to output_dir
        (default: model_dir) and returns the training metrics.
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
        trainer = Trainer(
            model=model,
            args=build_training_arguments(out, cfg, steps, eval_ds is not None),
            train_dataset=train_ds,
            eval_dataset=eval_ds,
            data_collator=lambda feats: collate_causal(feats, tok.pad_token_id),
            processing_class=tok,
        )
        ln_vocab = math.log(len(tok))
        metrics: dict = {"ln_vocab": round(ln_vocab, 4)}
        if eval_ds is not None:
            first = trainer.evaluate()["eval_loss"]
            if not math.isfinite(first):
                raise RuntimeError(f"[bad_init] initial eval loss is {first}")
            metrics["initial_eval_loss"] = round(first, 4)
        t0 = time.time()
        result = trainer.train(resume_from_checkpoint=cfg.resume_from_checkpoint)
        metrics.update(result.metrics)
        if eval_ds is not None:
            final = trainer.evaluate()
            metrics.update(final)
            metrics["eval_perplexity"] = round(math.exp(min(final["eval_loss"], 50)), 3)
        trainer.save_model(out)
        tok.save_pretrained(out)
        sample = None
        if cfg.sample_prompt:
            enc = tok(cfg.sample_prompt, return_tensors="pt").to(trainer.model.device)
            with torch.no_grad():
                gen = trainer.model.generate(**enc, max_new_tokens=40, do_sample=True, temperature=0.7, top_p=0.95,
                                             pad_token_id=tok.pad_token_id)
            sample = tok.decode(gen[0][enc["input_ids"].shape[1]:], skip_special_tokens=True)
        with open(f"{out}/beck_training_metrics.json", "w") as fh:
            json.dump({**metrics, "sample": sample}, fh, indent=2)
        return {"output_dir": out, "max_steps": steps, "metrics": metrics, "sample": sample,
                "seconds": round(time.time() - t0, 1)}
