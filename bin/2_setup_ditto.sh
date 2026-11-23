#!/usr/bin/env bash
# ==============================================================================
# Ditto TalkingHead (LivePortrait) + LP_voice2face.py Installer for AWS g7e.2xlarge
# Target GPU: NVIDIA RTX PRO 6000 Blackwell Server Edition (96GB VRAM, sm_120)
# ==============================================================================
set -euo pipefail

DITTO_ROOT="${DITTO_ROOT:-/python/ditto-talkinghead}"
CUSTOM_LIBS_DIR="/python/custom_libs"
SUDO=""
if [ "$(id -u)" -ne 0 ]; then
    SUDO="sudo"
fi

echo "=== [1/7] Installing system & headless multimedia dependencies ==="
if command -v apt-get &>/dev/null; then
    $SUDO apt-get update -y
    $SUDO DEBIAN_FRONTEND=noninteractive apt-get install -y \
        git git-lfs curl ca-certificates build-essential pkg-config \
        python3-dev python3-pip python3-venv \
        ffmpeg libsndfile1 \
        libgl1 libegl1 libgles2 libglib2.0-0 libsm6 libxext6 libxrender1
elif command -v dnf &>/dev/null; then
    $SUDO dnf install -y \
        git git-lfs curl ca-certificates gcc gcc-c++ make pkgconfig \
        python3-devel python3-pip \
        ffmpeg-free libsndfile \
        mesa-libGL mesa-libEGL mesa-libGLES glib2 libSM libXext libXrender
fi
git lfs install --system || git lfs install

echo "=== [2/7] Detecting target Python environment ==="
# Automatically detect if /python is a virtualenv, or use active venv / system python3
if [ -x "/python/bin/python3" ]; then
    PYTHON_BIN="/python/bin/python3"
elif [ -n "${VIRTUAL_ENV:-}" ] && [ -x "${VIRTUAL_ENV}/bin/python3" ]; then
    PYTHON_BIN="${VIRTUAL_ENV}/bin/python3"
elif [ -n "${CONDA_PREFIX:-}" ] && [ -x "${CONDA_PREFIX}/bin/python3" ]; then
    PYTHON_BIN="${CONDA_PREFIX}/bin/python3"
else
    PYTHON_BIN="$(command -v python3)"
fi
echo "Using Python interpreter: ${PYTHON_BIN} ($(${PYTHON_BIN} --version))"

# Check if pip requires --break-system-packages (PEP 668 on Ubuntu 24.04+ system Python)
PIP_ARGS=("--no-cache-dir")
if "${PYTHON_BIN}" -m pip help install 2>&1 | grep -q -- "--break-system-packages"; then
    # Only pass --break-system-packages if not inside a virtualenv/conda env
    if "${PYTHON_BIN}" -c "import sys; sys.exit(0 if sys.prefix == sys.base_prefix else 1)"; then
        PIP_ARGS+=("--break-system-packages")
    fi
fi

"${PYTHON_BIN}" -m pip install "${PIP_ARGS[@]}" --upgrade pip setuptools wheel

echo "=== [3/7] Installing PyTorch with NVIDIA Blackwell (sm_120 / cu128) support ==="
NEED_TORCH_INSTALL=1
if "${PYTHON_BIN}" -c "import torch; assert torch.cuda.is_available(); assert 'sm_120' in torch.cuda.get_arch_list()" &>/dev/null; then
    echo "Existing PyTorch installation already supports CUDA & sm_120 (Blackwell)."
    NEED_TORCH_INSTALL=0
fi

if [ "${NEED_TORCH_INSTALL}" -eq 1 ]; then
    echo "Installing PyTorch (cu128) for NVIDIA Blackwell g7e.2xlarge..."
    "${PYTHON_BIN}" -m pip install "${PIP_ARGS[@]}" --upgrade \
        torch torchvision torchaudio \
        --index-url https://download.pytorch.org/whl/cu128
fi

echo "=== [4/7] Installing pip requirements for LP_voice2face.py & Ditto LivePortrait ==="
"${PYTHON_BIN}" -m pip install "${PIP_ARGS[@]}" \
    "numpy>=1.26.4,<2.1.0" \
    scipy \
    soundfile \
    librosa \
    Pyro5 \
    opencv-python-headless \
    onnxruntime-gpu \
    mediapipe \
    scikit-image \
    imageio \
    imageio-ffmpeg \
    tqdm \
    filetype \
    cython \
    colored \
    polygraphy \
    einops \
    "huggingface_hub[hf_transfer]"

echo "=== [5/7] Registering NVIDIA CUDA/cuDNN shared libraries for ONNX Runtime GPU ==="
# Ensures onnxruntime-gpu CUDAExecutionProvider finds libcudnn.so.9 & libcublas.so.12 from PyTorch
SITE_PACKAGES="$("${PYTHON_BIN}" -c "import site; print(site.getsitepackages()[0])")"
if [ -d "${SITE_PACKAGES}/nvidia" ]; then
    find "${SITE_PACKAGES}/nvidia" -maxdepth 2 -name "lib" -type d \
        | $SUDO tee /etc/ld.so.conf.d/nvidia-torch-wheels.conf >/dev/null
    $SUDO ldconfig
fi

echo "=== [6/7] Cloning antgroup/ditto-talkinghead into ${DITTO_ROOT} ==="
$SUDO mkdir -p "$(dirname "${DITTO_ROOT}")" "${CUSTOM_LIBS_DIR}"
$SUDO chown -R "$(id -u):$(id -g)" "$(dirname "${DITTO_ROOT}")"

if [ ! -d "${DITTO_ROOT}/.git" ]; then
    rm -rf "${DITTO_ROOT}"
    git clone https://github.com/antgroup/ditto-talkinghead.git "${DITTO_ROOT}"
else
    echo "Updating existing repository at ${DITTO_ROOT}..."
    git -C "${DITTO_ROOT}" pull --ff-only || true
fi

# Register /python/ditto-talkinghead and /python/custom_libs in site-packages (.pth)
# so `import stream_pipeline_offline` and `from LP_voice2face import *` always resolve
cat <<EOF | $SUDO tee "${SITE_PACKAGES}/ditto_lp_paths.pth" >/dev/null
${DITTO_ROOT}
${CUSTOM_LIBS_DIR}
EOF

echo "=== [7/7] Downloading Ditto PyTorch & HuBERT/InsightFace/MediaPipe checkpoints ==="
# Downloads only ditto_cfg/* and ditto_pytorch/** (skips ~15GB of unused Ampere TensorRT engines)
export HF_HUB_ENABLE_HF_TRANSFER=1
DITTO_ROOT="${DITTO_ROOT}" "${PYTHON_BIN}" - <<'PYEOF'
import os
from huggingface_hub import snapshot_download

ditto_root = os.environ["DITTO_ROOT"]
ckpt_dir = os.path.join(ditto_root, "checkpoints")
os.makedirs(ckpt_dir, exist_ok=True)

print(f"Downloading digital-avatar/ditto-talkinghead checkpoints into {ckpt_dir} ...")
snapshot_download(
    repo_id="digital-avatar/ditto-talkinghead",
    local_dir=ckpt_dir,
    allow_patterns=["ditto_cfg/*", "ditto_pytorch/**"],
)

required_files = [
    "ditto_cfg/v0.4_hubert_cfg_pytorch.pkl",
    "ditto_pytorch/aux_models/2d106det.onnx",
    "ditto_pytorch/aux_models/det_10g.onnx",
    "ditto_pytorch/aux_models/face_landmarker.task",
    "ditto_pytorch/aux_models/hubert_streaming_fix_kv.onnx",
    "ditto_pytorch/aux_models/landmark203.onnx",
    "ditto_pytorch/models/appearance_extractor.pth",
    "ditto_pytorch/models/decoder.pth",
    "ditto_pytorch/models/lmdm_v0.4_hubert.pth",
    "ditto_pytorch/models/motion_extractor.pth",
    "ditto_pytorch/models/stitch_network.pth",
    "ditto_pytorch/models/warp_network.pth",
]

missing = [
    f for f in required_files
    if not os.path.isfile(os.path.join(ckpt_dir, f))
    or os.path.getsize(os.path.join(ckpt_dir, f)) == 0
]
if missing:
    raise RuntimeError(f"Missing or empty checkpoint files: {missing}")

print("All Ditto PyTorch and auxiliary ONNX/MediaPipe checkpoints verified!")
PYEOF

echo "=== Running Environment Smoke Test ==="
DITTO_ROOT="${DITTO_ROOT}" "${PYTHON_BIN}" - <<'PYEOF'
import os
import sys
import torch
import onnxruntime as ort
import mediapipe as mp
import librosa
import soundfile as sf
import Pyro5.api

ditto_root = os.environ["DITTO_ROOT"]
if ditto_root not in sys.path:
    sys.path.insert(0, ditto_root)

import stream_pipeline_offline
from stream_pipeline_offline import StreamSDK

print("------------------------------------------------------------")
print(f"PyTorch Version       : {torch.__version__}")
print(f"CUDA Available        : {torch.cuda.is_available()}")
if torch.cuda.is_available():
    print(f"GPU Device            : {torch.cuda.get_device_name(0)}")
    print(f"Compute Capability    : {torch.cuda.get_device_capability(0)}")
    print(f"VRAM                  : {torch.cuda.get_device_properties(0).total_memory / 1e9:.1f} GB")
print(f"ONNX Runtime Providers: {ort.get_available_providers()}")
print(f"StreamSDK Imported    : {StreamSDK}")
print("------------------------------------------------------------")
PYEOF

echo "Installation complete! You can now run: /python/bin/run_lp2face"
