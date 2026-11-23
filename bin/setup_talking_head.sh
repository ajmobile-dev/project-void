#!/bin/bash

# Exit immediately if a command exits with a non-zero status
set -e

echo "=========================================================="
echo "Starting Prerequisites Setup for G5.4xlarge (A10G GPU)"
echo "=========================================================="

# 1. Update OS System Packages and install Media & Build libraries
echo "--> Installing system multimedia and compilation dependencies..."
sudo apt-get update && sudo apt-get install -y \
    ffmpeg \
    libsm6 \
    libxext6 \
    libgl1 \
    libglib2.0-0 \
    build-essential \
    cmake \
    git \
    python3-dev \
    python3-pip \
    python3-venv

# 2. Clean up any conflicting global packages and install modern build tools


# 3. Create and activate a clean, isolated virtual environment
echo "--> Setting up a Python 3.12 virtual environment..."
#/python/.venv/bin/python -m venv /python/venv_talking_head
source /python/.venv/bin/activate

echo "--> Upgrading base Python packaging tools..."
/python/.venv/bin/python -m pip install --upgrade pip setuptools wheel pybind11
/python/.venv/bin/python -m pip install moviepy imageio opencv-python-headless resampy

# 4. Install CUDA-optimized PyTorch
# The A10G is an Ampere card; CUDA 12.4 provides excellent native compilation support
echo "--> Installing PyTorch 2.4+ optimized for CUDA 12.4..."
/python/.venv/bin/python -m pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu126

# 5. Install high-speed processing dependencies
# Using decord and huggingface_hub for fast data pipelines
echo "--> Installing deep learning framework dependencies..."
/python/.venv/bin/python -m pip install \
    huggingface_hub \
    diffusers \
    transformers \
    accelerate \
    safetensors \
    einops \
    omegaconf \
    gradio \
    opencv-python \
    decord \
    soundfile \
    librosa

# 6. Pre-compile required CUDA Extensions (Required by many fast frameworks)
# Many high-speed pipelines require custom C++/CUDA rasterization or attention headers
echo "--> Pre-building architectural compilation libraries..."
/python/.venv/bin/python -m pip install xformers --index-url https://download.pytorch.org/whl/cu126
/python/.venv/bin/python -m pip install insightface onnxruntime-gpu
echo "=========================================================="
echo "SUCCESS: Prerequisites are fully configured!"
echo "=========================================================="
echo "To begin using your new environment, run:"
echo "source venv_talking_head/bin/activate"
echo "----------------------------------------------------------"
echo "CRITICAL: Remember to clean up your VRAM! Run 'kill -9 1081' to free up the 16GB of blocked GPU memory."
echo "=========================================================="
