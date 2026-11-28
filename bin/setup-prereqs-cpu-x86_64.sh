#!/usr/bin/env bash
# Project Void prerequisites for Linux x86-64 machines without an NVIDIA GPU: the ThinkPad, zeus,
# a CPU-only EC2 instance or VM. Fedora (written on Fedora 44) or Ubuntu/Debian.
#
#   - OS packages: compilers, OpenBLAS, audio (ALSA, PortAudio, PulseAudio), ffmpeg, GL, GStreamer
#     bindings, turbojpeg
#   - Python 3.12 venv (default /python/.venv) with the full stack: PyTorch from PyTorch's CPU index
#     (no 3 GB of CUDA libraries), onnxruntime, transformers, speech, vision, UI, Pyro5 services
#   - llama-cpp-python compiled for this CPU, and llama.cpp's llama-server (bin/build_llama_cpp.sh)
#
# Run as the user that owns /python (not root, so the venv isn't root-owned); OS packages use sudo.
# Safe to rerun.
#
# Options (environment variables), in addition to the common ones in prereqs-lib.sh:
#   PORTABLE=1     build llama.cpp for every x86-64 CPU (an image that runs anywhere) instead of
#                  this machine's CPU only (-march=native, the fastest here; Andy's P70 setting)
#   PROFILE=broker core packages only (no torch): Sam's rule for the broker tier
#   WITH_DITTO=1, WITH_CHATTERBOX=1, WITH_TENSORFLOW=1, WITH_STABLE_AUDIO=1, SKIP_DLIB=1,
#   SKIP_LLAMA_SERVER=1, FRESH=1, SKIP_SYSTEM=1
#
# Author: Luther (Claude, Claude Code), 2026-11-27.
set -euo pipefail
PORTABLE="${PORTABLE:-0}"
DLIB_USE_CUDA="${DLIB_USE_CUDA:-0}"   # no GPU: dlib must not build its CUDA code (face_recognition)
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/prereqs-lib.sh"
start_log void-prereqs-cpu

[[ "$(uname -s)" == Linux && "$(uname -m)" == x86_64 ]] || die "this script is for Linux x86-64 (found $(uname -s) $(uname -m))"
source /etc/os-release
DISTRO="${ID:-unknown}"
say "Project Void prerequisites, CPU: $PRETTY_NAME, $(nproc) threads, repo $REPO, venv $VENV"
[[ -d "$REPO/bin" && -d "$REPO/custom_libs" ]] || die "$REPO is not the project checkout"
grep -q avx2 /proc/cpuinfo || warn "this CPU has no AVX2: PyTorch and llama.cpp will be slow"
if lspci 2>/dev/null | grep -qi nvidia; then
    warn "an NVIDIA GPU is present; setup-prereqs-nvidia-ec2.sh installs the CUDA builds instead"
fi
[[ $EUID -eq 0 ]] && warn "running as root: $VENV will be owned by root (run as the user that owns $REPO instead)"

# ---------------------------------------------------------------- OS packages
if [[ "$SKIP_SYSTEM" != 1 ]]; then
    say "OS packages (compilers, OpenBLAS, audio, video, GL, GStreamer bindings, turbojpeg)"
    case "$DISTRO" in
        fedora)
            as_root dnf -y install gcc gcc-c++ gcc-gfortran make cmake ninja-build pkgconf-pkg-config git git-lfs curl rsync \
                python3.12 python3.12-devel openblas-devel alsa-lib-devel portaudio-devel pulseaudio-libs libsndfile \
                ffmpeg-free ffmpeg-free-devel speexdsp-devel sdl2-compat-devel mesa-libGL mesa-libEGL libSM libXext libXrender \
                libxkbcommon-x11 xcb-util-cursor gobject-introspection-devel cairo-gobject-devel cairo-devel \
                gstreamer1 gstreamer1-plugins-base turbojpeg-devel libjpeg-turbo-devel espeak-ng mpv swig ;;
        ubuntu|debian)
            as_root apt-get update -y
            as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y build-essential gfortran cmake ninja-build pkg-config \
                git git-lfs curl rsync python3.12 python3.12-venv python3.12-dev libopenblas-dev libasound2-dev portaudio19-dev \
                libpulse0 libsndfile1 ffmpeg libavcodec-dev libavformat-dev libavutil-dev libswscale-dev libspeexdsp-dev \
                libsdl2-dev libgl1 libegl1 libsm6 libxext6 libxrender1 libxkbcommon-x11-0 libxcb-cursor0 \
                libgirepository-2.0-dev libcairo2-dev gir1.2-gstreamer-1.0 libturbojpeg0-dev espeak-ng mpv swig ;;
        *) warn "unknown distribution $DISTRO: install compilers, portaudio, alsa, libsndfile, ffmpeg, GL, gobject-introspection and turbojpeg yourself" ;;
    esac
    git lfs install >/dev/null 2>&1 || true
fi

# ---------------------------------------------------------------- Python
ensure_venv
if [[ "$PROFILE" != broker ]]; then
    install_torch "https://download.pytorch.org/whl/cpu"
fi
install_python_stack "$PREREQ_DIR/prereqs-linux.txt" "$PREREQ_DIR/prereqs-cpu.txt"

if [[ "$PROFILE" != broker ]]; then
    if [[ "$PORTABLE" == 1 ]]; then
        build_llama_cpp_python "-DGGML_NATIVE=OFF -DGGML_BLAS=ON -DGGML_BLAS_VENDOR=OpenBLAS"
        build_llama_server cpu PORTABLE=1
    else
        build_llama_cpp_python "-DGGML_NATIVE=ON -DGGML_BLAS=ON -DGGML_BLAS_VENDOR=OpenBLAS"
        build_llama_server cpu PORTABLE=0
    fi
    clone_ditto
    install_stable_audio
    install_chatterbox --index-url https://download.pytorch.org/whl/cpu --extra-index-url https://pypi.org/simple
fi

verify_imports cpu
write_env_file_hint
say "Done (log: $LOG)"
