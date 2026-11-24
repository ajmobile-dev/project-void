#!/usr/bin/env python3
"""
LoRA / QLoRA fine-tune of Gemma 4 (E2B or E4B) to recognize a speaker.

Trains the text decoder only; the audio encoder and projector stay frozen, so the
original mmproj GGUF keeps working in llama.cpp. Loss is on the answer tokens only.
Plan and reasoning: research/steve/2026-11-24-finetune-plan.md

Typical runs on node-1 (T4, 16 GB, no bf16):

    # 1. Smoke test: 20 steps, check memory and that the loss isn't NaN in fp16
    python bin/train_voice_lora.py --dataset voice_training/datasets/andy --out voice_runs/e2b-smoke --max-steps 20

    # 2. E2B, fp16 LoRA
    python bin/train_voice_lora.py --dataset voice_training/datasets/andy --out voice_runs/e2b

    # 3. E4B, QLoRA
    python bin/train_voice_lora.py --model google/gemma-4-e4b-it --qlora --dataset voice_training/datasets/andy --out voice_runs/e4b

    # fp16 overflow fallback (QLoRA with fp32 compute)
    ... --qlora --fp32-compute

Rerun the same command after a spot interruption: it resumes from the newest checkpoint.
Relative paths resolve against $DATA_DIR (default: current directory).
HF_TOKEN in the environment gives access to the gated Gemma 4 repositories.

Requirements (separate venv): torch, transformers>=5.5.0 (tested against 5.24.0 source),
peft, bitsandbytes (only for --qlora), soundfile, numpy.
"""

import argparse
import json
import math
import os
import sys
import threading
import time
import urllib.request
from pathlib import Path

# Less fragmentation on a nearly full 16 GB card; must be set before torch initializes CUDA.
os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "custom_libs"))
from voice_finetune import ATTN_IMPLEMENTATION, DEFAULT_BASE_MODEL, VoiceCollator, load_rows, make_fp16_safe, resolve  # noqa: E402

LORA_TARGETS = r".*language_model.*\.(q_proj|k_proj|v_proj|o_proj|gate_proj|up_proj|down_proj)$"
SPOT_URL = "http://169.254.169.254/latest/meta-data/spot/instance-action"


def parse_args():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dataset", required=True, help="Output folder of build_voice_dataset.py")
    ap.add_argument("--out", required=True, help="Run folder: checkpoints, final adapter, logs")
    ap.add_argument("--model", default=DEFAULT_BASE_MODEL, help=f"Base model (default {DEFAULT_BASE_MODEL})")
    ap.add_argument("--qlora", action="store_true", help="Load the base in 4-bit NF4 (needed for E4B on 16 GB)")
    ap.add_argument("--fp32-compute", action="store_true", help="fp16 overflow fallback: fp32 compute (slower)")
    ap.add_argument("--epochs", type=float, default=3)
    ap.add_argument("--max-steps", type=int, default=-1, help="Stop after N steps (smoke test)")
    ap.add_argument("--lr", type=float, default=None, help="Default 1e-4 (LoRA) or 2e-4 (QLoRA)")
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--grad-accum", type=int, default=1)
    ap.add_argument("--lora-r", type=int, default=16)
    ap.add_argument("--lora-alpha", type=int, default=32)
    ap.add_argument("--lora-dropout", type=float, default=0.05)
    ap.add_argument("--save-steps", type=int, default=25)
    ap.add_argument("--patience", type=int, default=3,
                    help="Early stopping: evaluations (one every --save-steps) without val-loss improvement")
    ap.add_argument("--seed", type=int, default=1234)
    ap.add_argument("--no-spot-watch", action="store_true", help="Don't poll the EC2 spot interruption notice")
    return ap.parse_args()


def load_model(args, torch):
    from transformers import Gemma4ForConditionalGeneration

    compute_dtype = torch.float32 if args.fp32_compute else torch.float16
    kwargs = {"attn_implementation": ATTN_IMPLEMENTATION, "device_map": {"": 0}}
    if args.qlora:
        from transformers import BitsAndBytesConfig

        kwargs["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_use_double_quant=True,
            bnb_4bit_compute_dtype=compute_dtype,
            # Keep the encoders, projectors and output head out of 4-bit.
            llm_int8_skip_modules=["audio_tower", "vision_tower", "embed_audio", "embed_vision", "lm_head"],
        )
        kwargs["dtype"] = torch.float16  # non-quantized parts (embeddings) stay 16-bit
    else:
        kwargs["dtype"] = compute_dtype
    return Gemma4ForConditionalGeneration.from_pretrained(args.model, **kwargs)


def add_lora(model, args, torch):
    from peft import LoraConfig, get_peft_model

    for p in model.parameters():
        p.requires_grad = False
    model.activation_checkpointing_enable({"use_reentrant": False})
    model.enable_input_require_grads()
    model.config.use_cache = False
    cfg = LoraConfig(
        r=args.lora_r, lora_alpha=args.lora_alpha, lora_dropout=args.lora_dropout,
        target_modules=LORA_TARGETS, bias="none", task_type="CAUSAL_LM",
    )
    model = get_peft_model(model, cfg)
    # fp16 mixed precision needs fp32 master weights for the trainable parameters.
    for p in model.parameters():
        if p.requires_grad:
            p.data = p.data.float()
    targeted = {n.split(".")[-1] for n, m in model.named_modules() if hasattr(m, "lora_A") and "language_model" in n}
    stray = [n for n, m in model.named_modules() if hasattr(m, "lora_A") and "language_model" not in n]
    if stray:
        raise SystemExit(f"LoRA landed outside the text decoder: {stray[:5]}")
    print(f"LoRA on text-decoder modules: {sorted(targeted)}")
    model.print_trainable_parameters()
    return model


def answer_positions(labels):
    """For each row, the positions whose logits predict an answer token, padded to the same count.

    Returns (positions [B, K], targets [B, K]); padded slots repeat a valid position with target -100."""
    import torch

    predicts = labels[:, 1:] != -100  # position j predicts token j + 1
    k = int(predicts.sum(dim=1).max())
    positions = torch.zeros(labels.shape[0], k, dtype=torch.long, device=labels.device)
    targets = torch.full((labels.shape[0], k), -100, dtype=labels.dtype, device=labels.device)
    for b in range(labels.shape[0]):
        pos = predicts[b].nonzero().squeeze(1)
        if pos.numel() == 0:
            raise ValueError(f"Row {b} has no answer tokens")
        positions[b, : pos.numel()] = pos
        positions[b, pos.numel():] = pos[-1]
        targets[b, : pos.numel()] = labels[b, pos + 1]
    return positions, targets


def make_trainer_class():
    import torch
    from transformers import Trainer

    class AnswerOnlyTrainer(Trainer):
        """Computes vocabulary logits only where the answer is predicted (2-3 positions per clip) instead
        of at all ~175 positions: 262k-vocabulary logits for a whole batch are about 1.4 GB in fp32,
        which ran a T4 out of memory. The loss is identical: every other position is masked anyway."""

        loss_is_scaled_for_ga = False  # per-batch mean; Trainer divides by gradient accumulation steps

        def compute_loss(self, model, inputs, return_outputs=False, num_items_in_batch=None):
            inputs = dict(inputs)
            labels = inputs.pop("labels")
            positions, targets = answer_positions(labels)
            outputs = model(**inputs, logits_to_keep=positions)
            logits = outputs.logits.float()
            loss = torch.nn.functional.cross_entropy(
                logits.reshape(-1, logits.shape[-1]), targets.reshape(-1), ignore_index=-100)
            return (loss, outputs) if return_outputs else loss

    return AnswerOnlyTrainer


def make_callbacks(args, out: Path):
    from transformers import TrainerCallback

    class NanGuard(TrainerCallback):
        def on_log(self, a, state, control, logs=None, **kw):
            loss = (logs or {}).get("loss")
            if loss is not None and not math.isfinite(loss):
                print(f"\n[stop] Loss is {loss} at step {state.global_step}: fp16 overflow. "
                      f"Rerun with --qlora --fp32-compute.")
                (out / "NAN_LOSS").write_text(f"step {state.global_step}\n")
                control.should_training_stop = True

    class MemoryReport(TrainerCallback):
        def on_log(self, a, state, control, logs=None, **kw):
            import torch
            if logs is not None and torch.cuda.is_available():
                logs["peak_vram_gb"] = round(torch.cuda.max_memory_allocated() / 2**30, 2)

    class SpotWatch(TrainerCallback):
        """Polls the EC2 spot notice; on a 2-minute warning, checkpoints and stops."""

        def __init__(self):
            self.notice = threading.Event()
            threading.Thread(target=self._poll, daemon=True).start()

        def _poll(self):
            while not self.notice.is_set():
                try:
                    with urllib.request.urlopen(SPOT_URL, timeout=1) as r:
                        if r.status == 200:
                            print(f"\n[spot] Interruption notice: {r.read().decode()[:200]}")
                            self.notice.set()
                except Exception:
                    pass  # 404 = no notice; no metadata endpoint = not on EC2 or IMDSv2-only
                time.sleep(5)

        def on_step_end(self, a, state, control, **kw):
            if self.notice.is_set():
                control.should_save = True
                control.should_training_stop = True

    cbs = [NanGuard(), MemoryReport()]
    if not args.no_spot_watch:
        cbs.append(SpotWatch())
    return cbs


def main():
    args = parse_args()
    import torch
    from transformers import AutoProcessor, EarlyStoppingCallback, TrainingArguments, set_seed
    from transformers.trainer_utils import get_last_checkpoint

    if not torch.cuda.is_available():
        raise SystemExit("No CUDA device. This script is for a GPU host (node-1).")
    print(f"GPU {torch.cuda.get_device_name()}, arch list {torch.cuda.get_arch_list()}")
    set_seed(args.seed)

    dataset, out = resolve(args.dataset), resolve(args.out)
    out.mkdir(parents=True, exist_ok=True)
    train_rows, val_rows = load_rows(dataset, "train"), load_rows(dataset, "val")
    print(f"train {len(train_rows)} rows, val {len(val_rows)} rows")

    processor = AutoProcessor.from_pretrained(args.model)
    base_model = load_model(args, torch)
    print(f"fp16-safe audio mask value set on {make_fp16_safe(base_model)} config(s)")
    model = add_lora(base_model, args, torch)

    lr = args.lr or (2e-4 if args.qlora else 1e-4)
    # Evaluate at every save: the val set is small, and best-model tracking needs save_steps % eval_steps == 0.
    eval_steps = args.save_steps
    targs = TrainingArguments(
        output_dir=str(out / "checkpoints"),
        num_train_epochs=args.epochs,
        max_steps=args.max_steps,
        per_device_train_batch_size=args.batch,
        per_device_eval_batch_size=args.batch,
        gradient_accumulation_steps=args.grad_accum,
        learning_rate=lr,
        lr_scheduler_type="cosine",
        warmup_steps=0.05,  # transformers 5: a float < 1 is a fraction of total steps
        weight_decay=0.0,
        max_grad_norm=1.0,
        fp16=not args.fp32_compute,
        logging_steps=5,
        eval_strategy="steps",
        eval_steps=eval_steps,
        save_strategy="steps",
        save_steps=args.save_steps,
        save_total_limit=3,
        load_best_model_at_end=args.max_steps < 0,
        metric_for_best_model="eval_loss",
        greater_is_better=False,
        remove_unused_columns=False,
        prediction_loss_only=True,  # eval needs only the loss, not gathered logits
        dataloader_num_workers=4,
        report_to=[],
        seed=args.seed,
    )
    callbacks = make_callbacks(args, out)
    if args.max_steps < 0:
        callbacks.append(EarlyStoppingCallback(early_stopping_patience=args.patience))
    trainer = make_trainer_class()(
        model=model, args=targs, train_dataset=train_rows, eval_dataset=val_rows,
        data_collator=VoiceCollator(processor), callbacks=callbacks,
    )

    last = get_last_checkpoint(targs.output_dir) if Path(targs.output_dir).exists() else None
    if last:
        print(f"Resuming from {last}")
    t0 = time.time()
    result = trainer.train(resume_from_checkpoint=last)
    if (out / "NAN_LOSS").exists():
        raise SystemExit(1)

    final = out / "adapter"
    trainer.model.save_pretrained(final)
    processor.save_pretrained(final)
    summary = {
        "base_model": args.model, "qlora": args.qlora, "fp32_compute": args.fp32_compute,
        "dataset": str(dataset), "train_rows": len(train_rows), "val_rows": len(val_rows),
        "steps": result.global_step, "train_loss": result.training_loss,
        "eval": trainer.evaluate(), "minutes": round((time.time() - t0) / 60, 1),
        "peak_vram_gb": round(torch.cuda.max_memory_allocated() / 2**30, 2),
        "lr": lr, "lora_r": args.lora_r, "batch": args.batch * args.grad_accum,
    }
    (out / "train_summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))
    print(f"Adapter saved to {final}. Next: python bin/eval_voice_model.py --adapter {final} --dataset {args.dataset}")


if __name__ == "__main__":
    main()
