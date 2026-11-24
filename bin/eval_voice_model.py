#!/usr/bin/env python3
"""
Evaluate a Gemma 4 speaker-recognition model (base, or base + LoRA adapter) on a
split written by bin/build_voice_dataset.py.

Each clip is scored, not just generated: for every candidate label ("andy",
"unknown", ...) the script computes the log-probability of that answer given the
audio and prompt. score = logp(speaker) - logp(unknown). That gives a threshold
you can tune on val and apply to test, plus false-accept / false-reject rates.

    # Baseline: the untrained model
    python bin/eval_voice_model.py --dataset voice_training/datasets/andy --split test --out voice_runs/baseline

    # Fine-tuned, threshold picked on val then applied to test
    python bin/eval_voice_model.py --adapter voice_runs/e2b/adapter --dataset voice_training/datasets/andy --split test --tune-on val

    # Robustness: the same test clips with added noise / reverb / mic band-limiting
    python bin/eval_voice_model.py --adapter voice_runs/e2b/adapter --dataset voice_training/datasets/andy --split test --degrade reverb+noise

Writes predictions.csv and metrics.json to --out (default: next to the adapter).
Relative paths resolve against $DATA_DIR (default: current directory).
"""

import argparse
import csv
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "custom_libs"))
from voice_finetune import ATTN_IMPLEMENTATION, DEFAULT_BASE_MODEL, load_audio, make_fp16_safe, load_rows, prompt_and_full_text, resolve  # noqa: E402


def parse_args():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--split", default="test")
    ap.add_argument("--adapter", default=None, help="LoRA adapter folder from train_voice_lora.py (omit for baseline)")
    ap.add_argument("--model", default=None, help=f"Base model (default: from the adapter, else {DEFAULT_BASE_MODEL})")
    ap.add_argument("--qlora", action="store_true", help="Load the base in 4-bit (as trained)")
    ap.add_argument("--unknown-label", default="unknown")
    ap.add_argument("--tune-on", default=None, help="Pick the threshold on this split (e.g. val), apply it to --split")
    ap.add_argument("--degrade", default=None, choices=["noise", "reverb", "mic", "reverb+noise", "mic+noise"],
                    help="Apply build_voice_dataset.py augmentation to every clip before scoring")
    ap.add_argument("--limit", type=int, default=0, help="Score only the first N rows (quick check)")
    ap.add_argument("--out", default=None)
    ap.add_argument("--seed", type=int, default=7)
    return ap.parse_args()


def load(args):
    import torch
    from transformers import AutoProcessor, Gemma4ForConditionalGeneration

    base = args.model
    if base is None and args.adapter:
        cfg = json.loads((resolve(args.adapter) / "adapter_config.json").read_text())
        base = cfg.get("base_model_name_or_path")
    base = base or DEFAULT_BASE_MODEL
    kwargs = {"attn_implementation": ATTN_IMPLEMENTATION, "device_map": {"": 0} if torch.cuda.is_available() else None,
              "dtype": torch.float16 if torch.cuda.is_available() else torch.float32}
    if args.qlora:
        from transformers import BitsAndBytesConfig
        kwargs["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True,
            bnb_4bit_compute_dtype=torch.float16,
            llm_int8_skip_modules=["audio_tower", "vision_tower", "embed_audio", "embed_vision", "lm_head"])
    model = Gemma4ForConditionalGeneration.from_pretrained(base, **kwargs)
    make_fp16_safe(model)
    if args.adapter:
        from peft import PeftModel
        model = PeftModel.from_pretrained(model, str(resolve(args.adapter)))
    model.eval()
    # Exported adapters (bin/export_voice_adapter.py) don't carry processor files; use the base model's then.
    proc_src = base
    if args.adapter and (resolve(args.adapter) / "processor_config.json").exists():
        proc_src = str(resolve(args.adapter))
    processor = AutoProcessor.from_pretrained(proc_src)
    processor.tokenizer.padding_side = "right"
    return model, processor, base


def with_label(row: dict, label: str) -> dict:
    msgs = [m if m["role"] != "assistant" else {**m, "content": [{"type": "text", "text": label}]}
            for m in row["messages"]]
    return {**row, "messages": msgs, "label": label}


def score_row(model, processor, row, audio, candidates):
    """Sum of log-probabilities of each candidate answer's tokens."""
    import torch

    prompt, _ = prompt_and_full_text(processor, row)
    fulls = [prompt_and_full_text(processor, with_label(row, c))[1] for c in candidates]
    enc = processor(text=fulls, audio=[audio] * len(candidates), return_tensors="pt", padding=True)
    n_prompt = int(processor(text=[prompt], audio=[audio], return_tensors="pt")["attention_mask"].sum())
    keys = ("input_ids", "attention_mask", "input_features", "input_features_mask", "mm_token_type_ids")
    enc = {k: v.to(model.device) for k, v in enc.items() if k in keys}
    with torch.no_grad():
        logits = model(**enc).logits.float()
    logp = torch.log_softmax(logits[:, :-1], dim=-1)
    target = enc["input_ids"][:, 1:]
    tok_logp = logp.gather(-1, target.unsqueeze(-1)).squeeze(-1)
    scores = {}
    for i, c in enumerate(candidates):
        end = int(enc["attention_mask"][i].sum()) - 1
        scores[c] = float(tok_logp[i, n_prompt - 1:end].sum())  # positions predicting the answer tokens
    return scores


def evaluate_split(model, processor, args, split, degrade=None):
    rows = load_rows(resolve(args.dataset), split)
    if args.limit:
        rows = rows[: args.limit]
    candidates = sorted({r["label"] for r in rows} | {args.unknown_label})
    if degrade:
        sys.path.insert(0, str(HERE))
        from build_voice_dataset import augment
        rng = np.random.default_rng(args.seed)
    results = []
    for i, r in enumerate(rows, 1):
        audio = load_audio(r["audio_path"])
        if degrade:
            audio = np.clip(augment(audio, rng, degrade), -1, 1).astype(np.float32)
        s = score_row(model, processor, r, audio, candidates)
        best_speaker = max((c for c in candidates if c != args.unknown_label), key=lambda c: s[c])
        results.append({"file": r["audio"], "label": r["label"], "best_speaker": best_speaker,
                        "score": s[best_speaker] - s[args.unknown_label], **{f"logp_{c}": s[c] for c in candidates}})
        if i % 20 == 0:
            print(f"  {split}: {i}/{len(rows)}")
    return results


def metrics(results, threshold, unknown):
    pos = [r for r in results if r["label"] != unknown]
    neg = [r for r in results if r["label"] == unknown]
    def predict(r):
        return r["best_speaker"] if r["score"] > threshold else unknown
    fa = sum(predict(r) != unknown for r in neg)
    fr = sum(predict(r) == unknown for r in pos)
    wrong_name = sum(predict(r) not in (unknown, r["label"]) for r in pos)
    correct = sum(predict(r) == r["label"] for r in results)
    return {
        "threshold": round(threshold, 4),
        "accuracy": round(correct / len(results), 4) if results else None,
        "false_accept_rate": round(fa / len(neg), 4) if neg else None,
        "false_reject_rate": round(fr / len(pos), 4) if pos else None,
        "false_accepts": fa, "false_rejects": fr, "wrong_name": wrong_name,
        "positives": len(pos), "negatives": len(neg),
    }


def equal_error_threshold(results, unknown):
    """Threshold where false-accept and false-reject rates are closest."""
    scores = sorted({r["score"] for r in results})
    cands = [scores[0] - 1] + [(a + b) / 2 for a, b in zip(scores, scores[1:])] + [scores[-1] + 1]
    def gap(t):
        m = metrics(results, t, unknown)
        return abs((m["false_accept_rate"] or 0) - (m["false_reject_rate"] or 0))
    return min(cands, key=gap)


def main():
    args = parse_args()
    out = resolve(args.out) if args.out else (resolve(args.adapter).parent / "eval" if args.adapter else resolve("voice_runs/baseline"))
    tag = args.split + (f"-{args.degrade.replace('+', '-')}" if args.degrade else "")
    out.mkdir(parents=True, exist_ok=True)

    model, processor, base = load(args)
    report = {"base_model": base, "adapter": args.adapter, "dataset": args.dataset, "split": args.split,
              "degrade": args.degrade}
    if args.tune_on:
        tune = evaluate_split(model, processor, args, args.tune_on)
        threshold = equal_error_threshold(tune, args.unknown_label)
        report["tuned_on"] = {"split": args.tune_on, **metrics(tune, threshold, args.unknown_label)}
    else:
        threshold = 0.0

    results = evaluate_split(model, processor, args, args.split, args.degrade)
    report["at_threshold"] = metrics(results, threshold, args.unknown_label)
    report["at_zero"] = metrics(results, 0.0, args.unknown_label)
    report["equal_error_on_this_split"] = metrics(results, equal_error_threshold(results, args.unknown_label),
                                                  args.unknown_label)

    with (out / f"predictions-{tag}.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(results[0].keys()))
        w.writeheader()
        w.writerows(results)
    (out / f"metrics-{tag}.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    print(f"Wrote {out}/predictions-{tag}.csv and metrics-{tag}.json")


if __name__ == "__main__":
    main()
