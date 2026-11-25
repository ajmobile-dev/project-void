#!/usr/bin/env bash
# Python packages for the Gemma 4 voice fine-tune (Steve's scripts):
#
#   1. /python/.venv (the main venv): numpy, scipy, soundfile for
#      bin/build_voice_dataset.py
#   2. /python/.venv-train (a separate venv): torch, transformers, peft,
#      bitsandbytes etc. from configs/voice_train_requirements.txt, for
#      bin/train_voice_lora.py and bin/eval_voice_model.py
#   3. Checks: imports work, and torch supports this GPU (the T4 needs sm_75)
#
# Safe to rerun. Meant to be called from setup2-projectreqs.sh after the main
# venv exists, or by hand. Uses each venv's own python, so it doesn't matter
# whether a venv is activated in the calling shell.
#
# Options (environment variables):
#   REPO=/python                 repo checkout (default: this script's parent folder)
#   MAIN_VENV=/python/.venv      venv that runs the dataset builder
#   TRAIN_VENV=/python/.venv-train  training venv (about 8 GB with CUDA libraries)
#   SKIP_TRAIN=1                 only install the builder packages
#   PYTHON=python3.12            interpreter used to create the training venv
set -euo pipefail

say() { printf '\n=== %s ===\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

REPO="${REPO:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
MAIN_VENV="${MAIN_VENV:-/python/.venv}"
TRAIN_VENV="${TRAIN_VENV:-/python/.venv-train}"
SKIP_TRAIN="${SKIP_TRAIN:-0}"
PYTHON="${PYTHON:-python3.12}"
REQS="$REPO/configs/voice_train_requirements.txt"

[[ -x "$MAIN_VENV/bin/python" ]] || die "$MAIN_VENV doesn't exist; run setup2-projectreqs.sh first (or set MAIN_VENV)"
[[ -f "$REQS" ]] || die "$REQS not found; is REPO=$REPO the repo checkout?"

say "Dataset builder packages in $MAIN_VENV"
"$MAIN_VENV/bin/python" -m pip install -q --upgrade pip
"$MAIN_VENV/bin/python" -m pip install -q numpy scipy soundfile
"$MAIN_VENV/bin/python" -c "import numpy, scipy, soundfile; print('builder packages OK: numpy', numpy.__version__, '| scipy', scipy.__version__, '| soundfile', soundfile.__version__)"

if [[ "$SKIP_TRAIN" == 1 ]]; then
    say "SKIP_TRAIN=1: not creating $TRAIN_VENV"
    exit 0
fi

say "Training venv in $TRAIN_VENV"
command -v "$PYTHON" >/dev/null || die "$PYTHON not found (set PYTHON=...)"
[[ -x "$TRAIN_VENV/bin/python" ]] || "$PYTHON" -m venv "$TRAIN_VENV"
"$TRAIN_VENV/bin/python" -m pip install -q --upgrade pip
echo "Installing $REQS (torch with CUDA libraries is several GB; this takes a few minutes)"
"$TRAIN_VENV/bin/python" -m pip install -q -r "$REQS"

say "Checking the training venv"
"$TRAIN_VENV/bin/python" - <<'EOF'
import importlib, sys
for name in ("torch", "torchvision", "transformers", "peft", "accelerate", "bitsandbytes", "PIL", "soundfile", "soxr", "scipy", "numpy", "datasets"):
    mod = importlib.import_module(name)
    print(f"{name:13s} {getattr(mod, '__version__', '?')}")
from transformers import Gemma4ForConditionalGeneration  # noqa: F401  (needs transformers >= 5.5.0)
from transformers.models.gemma4 import Gemma4ImageProcessorPil  # noqa: F401  (loaded by the processor even for audio)
import torch
if not torch.cuda.is_available():
    print("WARNING: torch sees no CUDA GPU. Check nvidia-smi; training needs the GPU.")
    sys.exit(0)
arch = torch.cuda.get_arch_list()
major, minor = torch.cuda.get_device_capability()
need = f"sm_{major}{minor}"
print(f"GPU {torch.cuda.get_device_name()} ({need}), torch CUDA {torch.version.cuda}, built for {arch}")
if need not in arch and f"compute_{major}{minor}" not in arch:
    print(f"ERROR: this torch build has no {need} kernels. Install a torch build that includes {need} "
          f"(for example the CUDA 12.x wheels from download.pytorch.org).")
    sys.exit(1)
x = torch.randn(256, 256, device="cuda", dtype=torch.float16)
print("fp16 matmul on GPU OK:", float((x @ x).float().abs().mean()) > 0)
EOF

say "Done"
echo "Build the dataset:  $MAIN_VENV/bin/python $REPO/bin/build_voice_dataset.py --help"
echo "Train / evaluate:   $TRAIN_VENV/bin/python $REPO/bin/train_voice_lora.py --help"
