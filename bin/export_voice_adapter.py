#!/usr/bin/env python3
"""
Package a trained voice-ID LoRA adapter for git: fp16 weights (half the fp32 size,
under GitHub's 100 MB per-file limit), its config, the training summary, the
evaluation results and a README with the base model, prompt and threshold.

    python bin/export_voice_adapter.py --run voice_runs/e2b --name e2b-andy
    -> voice_models/e2b-andy/{adapter_model.safetensors, adapter_config.json,
       train_summary.json, metrics-*.json, README.md}

The base model is not included: download it from Hugging Face (google/gemma-4-e2b-it or
-e4b-it). The processor also comes from the base model. Use the exported folder like the
original adapter:
    python bin/eval_voice_model.py --adapter voice_models/e2b-andy --dataset ... [--qlora for E4B]
or, for llama.cpp: convert_lora_to_gguf.py voice_models/e2b-andy --base <base model folder>

Needs numpy and safetensors (both in the training venv). Relative paths resolve against
$DATA_DIR (default: current directory).
"""

import argparse
import json
import os
import shutil
from pathlib import Path

import numpy as np

MAX_FILE_MB = 95  # GitHub rejects files over 100 MB


def resolve(p) -> Path:
    p = Path(p).expanduser()
    return p if p.is_absolute() else Path(os.environ.get("DATA_DIR", ".")).expanduser() / p


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", required=True, help="Training run folder (contains adapter/)")
    ap.add_argument("--name", required=True, help="Name for voice_models/<name>, e.g. e2b-andy")
    ap.add_argument("--out", default="voice_models")
    ap.add_argument("--keep-fp32", action="store_true", help="Don't convert to fp16")
    args = ap.parse_args()

    from safetensors.numpy import load_file, save_file

    run = resolve(args.run)
    adapter = run / "adapter"
    src = adapter / "adapter_model.safetensors"
    if not src.exists():
        raise SystemExit(f"{src} not found; is --run a train_voice_lora.py output folder?")
    dest = resolve(args.out) / args.name
    dest.mkdir(parents=True, exist_ok=True)

    tensors = load_file(str(src))
    if not args.keep_fp32:
        tensors = {k: v.astype(np.float16) if v.dtype == np.float32 else v for k, v in tensors.items()}
    save_file(tensors, str(dest / "adapter_model.safetensors"), metadata={"format": "pt"})
    shutil.copy2(adapter / "adapter_config.json", dest / "adapter_config.json")

    summary, metrics = {}, {}
    if (run / "train_summary.json").exists():
        shutil.copy2(run / "train_summary.json", dest / "train_summary.json")
        summary = json.loads((run / "train_summary.json").read_text())
    for m in sorted((run / "eval").glob("metrics-*.json")) if (run / "eval").exists() else []:
        shutil.copy2(m, dest / m.name)
        metrics[m.stem] = json.loads(m.read_text())

    cfg = json.loads((adapter / "adapter_config.json").read_text())
    base = cfg.get("base_model_name_or_path", "?")
    lines = [
        f"# Voice-ID adapter: {args.name}",
        "",
        f"- **Base model:** `{base}` (not included; download from Hugging Face)",
        f"- **Method:** LoRA r={cfg.get('r')}, alpha={cfg.get('lora_alpha')}, text decoder only; "
        f"{'QLoRA (4-bit base) during training' if summary.get('qlora') else 'fp16 base during training'}",
        f"- **Weights:** {'fp32' if args.keep_fp32 else 'fp16'}, {len(tensors)} tensors",
        f"- **Trained by:** bin/train_voice_lora.py, run `{args.run}`, {summary.get('steps', '?')} steps, "
        f"{summary.get('minutes', '?')} min, peak {summary.get('peak_vram_gb', '?')} GB",
        "",
        "## Prompt (must match at inference)",
        "",
        "User turn: the audio clip, then the text",
        "`Who is speaking in this audio? Answer with the speaker's name, or \"unknown\" if you don't recognize them.`",
        "The model answers with a name or `unknown`. Score = logp(name) - logp(unknown); accept when above the threshold.",
        "",
        "## Results",
        "",
    ]
    for name, m in metrics.items():
        for key in ("at_threshold", "equal_error_on_this_split"):
            r = m.get(key)
            if r:
                lines.append(f"- `{name}` {key}: threshold {r['threshold']}, false accepts "
                             f"{r['false_accepts']}/{r['negatives']}, false rejects {r['false_rejects']}/{r['positives']}")
    if not metrics:
        lines.append("- No evaluation found in the run folder (run bin/eval_voice_model.py first).")
    (dest / "README.md").write_text("\n".join(lines) + "\n")

    too_big = []
    for f in sorted(dest.iterdir()):
        mb = f.stat().st_size / 2**20
        print(f"{f.relative_to(dest.parent.parent) if dest.parent.parent in f.parents else f}: {mb:.1f} MB")
        if mb > MAX_FILE_MB:
            too_big.append(f.name)
    if too_big:
        raise SystemExit(f"Over {MAX_FILE_MB} MB, GitHub will reject: {too_big}. Use Git LFS or a smaller --lora-r.")
    print(f"Ready to commit: git add {args.out}/{args.name}")


if __name__ == "__main__":
    main()
