#!/usr/bin/env bash
# Project Void prerequisites for NVIDIA GPU hosts: every EC2 G-series instance (g4dn T4, g5 A10G,
# g6 L4, g6e L40S, g7/g7e Blackwell) and any other Linux x86-64 machine with an NVIDIA GPU.
# One script for all of them: the same CUDA 13 wheels and one llama.cpp build cover sm_75 to sm_120.
#
# Where it fits (Sam's image design: install everything CUDA needs, and let the boot-time
# delores-gpu-check service load and verify the right driver on whatever instance boots):
#
#   1. bin/setup1-sysreqs.sh       (root) Fedora update, base packages, repo in /python   -> reboot
#   2. bin/setup2-projectreqs.sh   (root) NVIDIA driver (RPM Fusion), CUDA toolkit, GPU check service -> reboot
#   3. this script                 the project's full Python stack with CUDA builds, llama-cpp-python and
#                                  llama-server for all G-series GPUs, Ditto, Steve's voice-training venv
#
# If step 2 has not been done (no working nvidia-smi), this script runs setup2-projectreqs.sh for
# you on Fedora and asks you to reboot and run it again. Safe to rerun.
#
# Run as the user that owns /python (root on Sam's EC2 images). OS packages are installed with sudo.
#
# Options (environment variables), in addition to the common ones in prereqs-lib.sh:
#   CUDA_ARCH='75;86;89;120'  GPU architectures for llama-cpp-python and llama-server
#                             (75 g4dn T4, 86 g5 A10G, 89 g6/g6e L4/L40S, 120 g7/g7e Blackwell)
#   ALLOW_NO_GPU=1            build an image on a machine without a working GPU (no driver check;
#                             needs the CUDA toolkit for the builds)
#   RUN_SAM_SETUP2=0          don't run setup2-projectreqs.sh when the driver is missing
#   WITH_DITTO=1 (default here), DITTO_WEIGHTS=1, WITH_VOICE_TRAIN=1 (default here),
#   WITH_CHATTERBOX=1, WITH_TENSORFLOW=1, WITH_STABLE_AUDIO=1, SKIP_DLIB=1, SKIP_LLAMA_SERVER=1,
#   PROFILE=broker, FRESH=1, SKIP_SYSTEM=1
#
# Author: Luther (Claude, Claude Code), 2026-11-27.
set -euo pipefail
WITH_DITTO="${WITH_DITTO:-1}"
WITH_VOICE_TRAIN="${WITH_VOICE_TRAIN:-1}"
CUDA_ARCH="${CUDA_ARCH:-75;86;89;120}"
ALLOW_NO_GPU="${ALLOW_NO_GPU:-0}"
RUN_SAM_SETUP2="${RUN_SAM_SETUP2:-1}"
DLIB_USE_CUDA="${DLIB_USE_CUDA:-1}"   # face_recognition on the GPU
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/prereqs-lib.sh"
start_log void-prereqs-nvidia

[[ "$(uname -s)" == Linux && "$(uname -m)" == x86_64 ]] || die "this script is for Linux x86-64 (found $(uname -s) $(uname -m))"
source /etc/os-release
DISTRO="${ID:-unknown}"
say "Project Void prerequisites, NVIDIA: $PRETTY_NAME, repo $REPO, venv $VENV"
[[ -d "$REPO/bin" && -d "$REPO/custom_libs" ]] || die "$REPO is not the project checkout (run bin/setup1-sysreqs.sh first on a new EC2 instance)"

# ---------------------------------------------------------------- driver and CUDA toolkit
[[ -f /etc/profile.d/cuda.sh ]] && source /etc/profile.d/cuda.sh
if [[ "$ALLOW_NO_GPU" != 1 ]] && ! nvidia-smi -L >/dev/null 2>&1; then
    if [[ "$DISTRO" == fedora && "$RUN_SAM_SETUP2" == 1 && -f "$REPO/bin/setup2-projectreqs.sh" ]]; then
        say "No working NVIDIA driver: running Sam's bin/setup2-projectreqs.sh (driver, CUDA toolkit, GPU check)"
        as_root bash "$REPO/bin/setup2-projectreqs.sh"
        cat <<EOF

The driver and CUDA toolkit are installed. Reboot, then run this script again:
  sudo systemctl reboot
  bash $0
EOF
        exit 0
    fi
    die "nvidia-smi does not work. Install the driver first (Fedora: bin/setup2-projectreqs.sh), or set ALLOW_NO_GPU=1 to build an image without a GPU."
fi
if nvidia-smi -L >/dev/null 2>&1; then
    nvidia-smi --query-gpu=name,compute_cap,memory.total,driver_version --format=csv,noheader | sed 's/^/GPU: /'
fi
HAVE_NVCC=0
command -v nvcc >/dev/null && HAVE_NVCC=1
[[ "$HAVE_NVCC" == 1 ]] && echo "CUDA toolkit: $(nvcc --version | grep -o 'release [0-9.]*')" \
    || warn "nvcc not found: llama-cpp-python and llama-server will be built for CPU. Install the CUDA toolkit (bin/setup2-projectreqs.sh) and rerun for GPU builds."

# ---------------------------------------------------------------- OS packages
if [[ "$SKIP_SYSTEM" != 1 ]]; then
    say "OS packages (compilers, audio, video, GL, GStreamer bindings, turbojpeg)"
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
    install_torch ""   # PyPI wheels: CUDA 13 libraries, sm_75 (T4) through sm_120 (Blackwell)
fi
install_python_stack "$PREREQ_DIR/prereqs-linux.txt" "$PREREQ_DIR/prereqs-nvidia.txt"

if [[ "$PROFILE" != broker ]]; then
    if [[ "$HAVE_NVCC" == 1 ]]; then
        build_llama_cpp_python "-DGGML_CUDA=on -DCMAKE_CUDA_ARCHITECTURES=${CUDA_ARCH} -DGGML_NATIVE=OFF"
    else
        build_llama_cpp_python "-DGGML_NATIVE=OFF"
    fi

    say "Registering the NVIDIA libraries from the wheels (onnxruntime-gpu finds cuDNN, cuBLAS and TensorRT)"
    SITE="$("$PY" -c 'import site; print(site.getsitepackages()[0])')"
    if [[ -d "$SITE/nvidia" || -d "$SITE/tensorrt_libs" ]]; then
        { find "$SITE/nvidia" -maxdepth 3 -type d -name lib 2>/dev/null; [[ -d "$SITE/tensorrt_libs" ]] && echo "$SITE/tensorrt_libs"; } \
            | as_root tee /etc/ld.so.conf.d/void-nvidia-wheels.conf >/dev/null
        as_root ldconfig
        echo "wrote /etc/ld.so.conf.d/void-nvidia-wheels.conf ($(wc -l < /etc/ld.so.conf.d/void-nvidia-wheels.conf) directories)"
    fi

    if [[ "$HAVE_NVCC" == 1 ]]; then
        build_llama_server cuda CUDA_ARCH="$CUDA_ARCH"
    else
        build_llama_server cpu PORTABLE=1
    fi
    clone_ditto
    install_stable_audio
    install_chatterbox
    if [[ "$WITH_VOICE_TRAIN" == 1 && -f "$REPO/bin/steve-install-pip-requirements.sh" ]]; then
        say "Steve's voice-ID training venv (bin/steve-install-pip-requirements.sh)"
        env MAIN_VENV="$VENV" REPO="$REPO" PYTHON="$PYTHON" bash "$REPO/bin/steve-install-pip-requirements.sh" \
            || warn "voice training venv failed; see the output above"
    fi
fi

verify_imports nvidia
write_env_file_hint
say "Done (log: $LOG)"
