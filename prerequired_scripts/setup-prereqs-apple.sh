#!/usr/bin/env bash
# Project Void prerequisites for macOS on Apple silicon (the MacBook Pro 2021 running
# bin/apple_gemma-4-server-final). Needs macOS 14 (Sonoma) or newer: PyTorch 2.15's Apple wheels
# require it.
#
#   - Homebrew packages: Python 3.12, cmake, ffmpeg, PortAudio, libsndfile, jpeg-turbo, SDL2,
#     espeak-ng, mpv, and llama.cpp (llama-server with Metal)
#   - Python 3.12 venv (default <repo>/.venv) with the full stack: PyTorch with Metal (MPS),
#     onnxruntime (CoreML), transformers, speech, vision, UI, Pyro5 services
#   - llama-cpp-python compiled with Metal
#
# Linux-only parts are skipped: PulseAudio/ALSA control (pulsectl, pyalsaaudio), GStreamer
# bindings (PyGObject), CUDA, TensorRT, bitsandbytes.
#
# The repo: on the Mac it lives in the python user's home (/Users/python, the same layout as
# /python on Linux); the script uses the checkout it is in. Run as that user, not with sudo.
#
# Options (environment variables), in addition to the common ones in prereqs-lib.sh:
#   SKIP_BREW=1    don't install Homebrew packages (same as SKIP_SYSTEM=1)
#   PROFILE=broker, WITH_DITTO=1, WITH_CHATTERBOX=1, WITH_TENSORFLOW=1, WITH_STABLE_AUDIO=1,
#   SKIP_DLIB=1, SKIP_LLAMA_SERVER=1, FRESH=1
#
# Author: Luther (Claude, Claude Code), 2026-11-27.
set -euo pipefail
SKIP_SYSTEM="${SKIP_BREW:-${SKIP_SYSTEM:-0}}"
DLIB_USE_CUDA=0   # no CUDA on macOS
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/prereqs-lib.sh"
start_log void-prereqs-apple

[[ "$(uname -s)" == Darwin ]] || die "this script is for macOS (found $(uname -s))"
[[ "$(uname -m)" == arm64 ]] || die "this script is for Apple silicon (found $(uname -m)); Intel Macs are not supported by current PyTorch"
MACOS="$(sw_vers -productVersion)"
[[ "${MACOS%%.*}" -ge 14 ]] || die "macOS $MACOS is too old: PyTorch 2.15 needs macOS 14 (Sonoma) or newer"
[[ $EUID -ne 0 ]] || die "run as the user that owns $REPO, not root (Homebrew refuses to run as root)"
say "Project Void prerequisites, Apple: macOS $MACOS ($(sysctl -n machdep.cpu.brand_string)), repo $REPO, venv $VENV"
[[ -d "$REPO/bin" && -d "$REPO/custom_libs" ]] || die "$REPO is not the project checkout"
export MACOSX_DEPLOYMENT_TARGET="${MACOSX_DEPLOYMENT_TARGET:-14.0}"

# ---------------------------------------------------------------- Homebrew
if [[ "$SKIP_SYSTEM" != 1 ]]; then
    command -v brew >/dev/null || [[ -x /opt/homebrew/bin/brew ]] || die "Homebrew is missing. Install it from https://brew.sh (one command), then rerun."
    [[ -x /opt/homebrew/bin/brew ]] && eval "$(/opt/homebrew/bin/brew shellenv)"
    say "Homebrew packages"
    brew install python@3.12 cmake ninja pkg-config git git-lfs ffmpeg portaudio libsndfile jpeg-turbo sdl2 espeak-ng mpv
    if [[ "$SKIP_LLAMA_SERVER" != 1 ]]; then
        brew install llama.cpp      # llama-server with Metal; replaces bin/build_llama_cpp.sh on the Mac
    fi
    git lfs install >/dev/null 2>&1 || true
fi
[[ -x /opt/homebrew/bin/brew ]] && eval "$(/opt/homebrew/bin/brew shellenv)"
if [[ "$PYTHON" == python3.12 && -x /opt/homebrew/opt/python@3.12/bin/python3.12 ]]; then
    PYTHON=/opt/homebrew/opt/python@3.12/bin/python3.12
fi
# PyTurboJPEG and PyAudio look for Homebrew's libraries here
export LDFLAGS="-L/opt/homebrew/lib ${LDFLAGS:-}" CPPFLAGS="-I/opt/homebrew/include ${CPPFLAGS:-}"
export DYLD_FALLBACK_LIBRARY_PATH="/opt/homebrew/lib${DYLD_FALLBACK_LIBRARY_PATH:+:$DYLD_FALLBACK_LIBRARY_PATH}"

# ---------------------------------------------------------------- Python
ensure_venv
if [[ "$PROFILE" != broker ]]; then
    install_torch ""   # PyPI wheels include Metal (MPS)
fi
install_python_stack "$PREREQ_DIR/prereqs-apple.txt"

if [[ "$PROFILE" != broker ]]; then
    build_llama_cpp_python "-DGGML_METAL=on"
    clone_ditto
    install_stable_audio
    install_chatterbox
    if command -v llama-server >/dev/null; then echo "llama-server: $(command -v llama-server) (Homebrew, Metal)"; fi
fi

verify_imports apple
cat <<EOF

Shell setup for the Mac (add to ~/.zprofile):
  export PYTHONPATH="$REPO/custom_libs"
  export PATH="$REPO/bin:\$PATH"
  export DELORES_DOCUMENTS_DIR="$REPO/documents"
  export DYLD_FALLBACK_LIBRARY_PATH="/opt/homebrew/lib"
  source "$VENV/bin/activate"
Models (core_models/ is not in git): $VENV/bin/python $PREREQ_DIR/fetch_core_models.py [--download]
Some scripts use /python paths. To make /python point at $REPO on macOS, add the line
  python<TAB>${REPO#/}
to /etc/synthetic.conf (sudo; a real tab, not spaces) and reboot.
EOF
say "Done (log: $LOG)"
