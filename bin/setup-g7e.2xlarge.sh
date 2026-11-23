#!/usr/bin/env bash

# ==============================================================================
# Unified Dependency Installation Script for Gemma-4 & XTTS-v2 on AWS G7
# Target Hardware: AWS g7.4xlarge (NVIDIA RTX PRO 4500 Blackwell Server Edition)
# Target Environment: Ubuntu Server, Python 3.12, CUDA Toolkit 13.4
# Target Compute Architecture: CUDA 13.4 Forward-Optimized (Hopper Base + Blackwell PTX JIT)
# ==============================================================================

if [ -z "${1:-}" ]
then
	echo "[ERROR] Missing python-version parameter. Usage: ./install_pipeline 3.12"
	exit 1
fi

sudo apt-get update -y && sudo apt-get install -y ffmpeg libavcodec-dev libavformat-dev libavutil-dev
apt -y install nvidia-cuda-toolkit
py_version="${1}"
_python="python${py_version}"

clear;
set -e

# 1. Establish clean, unified virtual environment
rm -rf ./venv
echo "[INFO] Initializing unified virtual environment using ${_python}..."
$_python -m venv ./venv
source ./venv/bin/activate

# Apply strict shell checking *after* safe activation
set -euo pipefail

# 2. CUDA 12.4 Forward-Optimized Configuration Constants
export CUDA_VERSION="13.4"
export TORCH_CUDA_ARCH_LIST="9.0"
export CMAKE_ARGS="-DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=90"



# 3. Verify System NVCC Compiler
if ! command -v nvcc &> /dev/null; then
    echo "[WARNING] 'nvcc' compiler not found in default PATH. Mapping standard fallbacks..."
    export PATH="/usr/local/cuda/bin:${PATH:-}"
    export LD_LIBRARY_PATH="/usr/local/cuda/lib64:${LD_LIBRARY_PATH:-}"
    
    if ! command -v nvcc &> /dev/null; then
        echo "[ERROR] CUDA Toolkit (nvcc) must be globally available for source compilation."
        exit 1
    fi
fi

echo "[INFO] Using nvcc compiler version:"
nvcc --version

# 4. Upgrade Foundational Installation Tools
echo "[INFO] Upgrading foundational installation tools..."
/python/.venv/bin/python3 -m pip install --upgrade pip setuptools wheel

# 5. Install PyTorch Ecosystem Mapped to CUDA 12.4 Runtimes
echo "[INFO] Installing PyTorch ecosystem with matching CUDA 13.4 runtime wheels..."
/python/.venv/bin/python3 -m pip install --no-cache-dir torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu134

# 6. Compile llama-cpp-python Natively for the Environment Target
echo "[INFO] Compiling llama-cpp-python with CUDA 13.4 JIT compilation blocks..."
/python/.venv/bin/python3 -m pip install --no-cache-dir --force-reinstall --no-binary llama-cpp-python llama-cpp-python[server]

# 7. Install XTTS-v2 & Hugging Face Integration Primitives
echo "[INFO] Installing coqui-tts fork and standardizing transformers version..."
/python/.venv/bin/python3 -m pip install --no-cache-dir coqui-tts
/python/.venv/bin/python3 -m pip install --no-cache-dir "transformers<5.0.0" --force-reinstall

# 8. Install Distributed Orchestration Primitives (Pyro5 Matrix)
echo "[INFO] Installing distributed orchestration dependencies..."
/python/.venv/bin/python3 -m pip install --no-cache-dir \
    Pyro5 \
    serpent \
    argparse

# 9. Comprehensive Pipeline Verification Step
echo "=== [VERIFICATION] Testing GPU Access, Compute Mappings, and Core Imports ==="
python3 -c "
import torch
import TTS
from llama_cpp import Llama
import Pyro5.api

print(f'-> PyTorch Version: {torch.__version__}')
print(f'-> CUDA Hardware Acceleration Available: {torch.cuda.is_available()}')
if torch.cuda.is_available():
    print(f'-> GPU Detection: {torch.cuda.get_device_name(0)}')
print('-> Core AI Engine Matrix stabilized and verified!')
"

echo "========================================================================="
echo "Pipeline installation complete! To activate your unified environment, run:"
echo "source ./venv/bin/activate"
echo "========================================================================="
