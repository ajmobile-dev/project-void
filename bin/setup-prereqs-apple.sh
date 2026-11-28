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
# The repo: on the Mac it is the python user's home, /Users/python (the same layout as /python on
# Linux); the script uses the checkout it is in. Run as that user, not with sudo.
#
# /python on macOS: the root of the disk is read-only, so mkdir /python fails even with sudo. macOS
# creates top-level links listed in /etc/synthetic.conf instead. This script adds the line
#   python<TAB>Users/python
# there (sudo asks for your password once) and asks macOS to create it now; if that does not work, the
# link appears after the next reboot. SIP stays on. Scripts with /python paths then work unchanged.
#
# Homebrew, the Xcode command-line tools and Python 3.12 may already be installed: brew skips what is
# there, and an existing venv is reused (a .venv link to a deleted venv is replaced with a real one).
#
# Options (environment variables), in addition to the common ones in prereqs-lib.sh:
#   SKIP_BREW=1    don't install Homebrew packages (same as SKIP_SYSTEM=1)
#   LINK_PYTHON=0  don't create the /python link
#   PROFILE=broker, WITH_DITTO=1, WITH_CHATTERBOX=1, WITH_TENSORFLOW=1, WITH_STABLE_AUDIO=1,
#   SKIP_DLIB=1, SKIP_LLAMA_SERVER=1, FRESH=1
#
# Author: Luther (Claude, Claude Code), 2026-11-27.
set -euo pipefail
SKIP_SYSTEM="${SKIP_BREW:-${SKIP_SYSTEM:-0}}"
DLIB_USE_CUDA=0   # no CUDA on macOS
LINK_PYTHON="${LINK_PYTHON:-1}"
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
xcode-select -p >/dev/null 2>&1 || die "the Xcode command-line tools are missing: run xcode-select --install, then rerun"

# ---------------------------------------------------------------- /python -> /Users/python
APFS_UTIL=/System/Library/Filesystems/apfs.fs/Contents/Resources/apfs.util
if [[ "$LINK_PYTHON" == 1 && "$REPO" != /python ]]; then
    if [[ -e /python ]]; then
        if [[ "$(cd /python && pwd -P)" == "$(cd "$REPO" && pwd -P)" ]]; then
            echo "/python -> $REPO: already there"
        else
            warn "/python exists but is not $REPO ($(cd /python && pwd -P)); leaving it alone"
        fi
    else
        say "/python -> $REPO (/etc/synthetic.conf)"
        ENTRY="$(printf 'python\t%s' "${REPO#/}")"
        if grep -qxF "$ENTRY" /etc/synthetic.conf 2>/dev/null; then
            echo "/etc/synthetic.conf already has the entry"
        elif grep -qE '^python([[:space:]]|$)' /etc/synthetic.conf 2>/dev/null; then
            warn "/etc/synthetic.conf has a different python entry; fix it by hand: $(grep -E '^python([[:space:]]|$)' /etc/synthetic.conf)"
        elif [[ -t 0 ]] || sudo -n true 2>/dev/null; then
            echo "Adding the entry (sudo may ask for your password)"
            printf '%s\n' "$ENTRY" | sudo tee -a /etc/synthetic.conf >/dev/null \
                && sudo chmod 644 /etc/synthetic.conf \
                || warn "could not write /etc/synthetic.conf"
        else
            warn "no terminal for sudo's password, so /etc/synthetic.conf was not changed. Run in Terminal:
  printf 'python\\t${REPO#/}\\n' | sudo tee -a /etc/synthetic.conf"
        fi
        if grep -qxF "$ENTRY" /etc/synthetic.conf 2>/dev/null && [[ -x "$APFS_UTIL" ]]; then
            sudo -n "$APFS_UTIL" -t >/dev/null 2>&1 || "$APFS_UTIL" -t >/dev/null 2>&1 || true
        fi
        if [[ -e /python ]]; then
            echo "/python -> $REPO: created"
        elif grep -qxF "$ENTRY" /etc/synthetic.conf 2>/dev/null; then
            note "/python appears after the next reboot (the entry is in /etc/synthetic.conf)"
        fi
    fi
fi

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

# ---------------------------------------------------------------- shell setup hints
# Only the lines the login files don't have yet. Nothing is written: the shell files are yours.
SHELL_FILES=("$HOME/.zprofile" "$HOME/.zshrc" "$HOME/.bash_profile" "$HOME/.profile")
MISSING=()
# compare without quotes: source /Users/python/.venv/bin/activate counts as the same line
SHELL_TEXT="$( (cat "${SHELL_FILES[@]}" 2>/dev/null || true) | tr -d "\"'")"
for line in "export PYTHONPATH=\"$REPO/custom_libs\"" "export PATH=\"$REPO/bin:\$PATH\"" \
            "export DELORES_DOCUMENTS_DIR=\"$REPO/documents\"" "export DYLD_FALLBACK_LIBRARY_PATH=\"/opt/homebrew/lib\"" \
            "source \"$VENV/bin/activate\""; do
    [[ "$SHELL_TEXT" == *"${line//\"/}"* ]] || MISSING+=("$line")
done
if ((${#MISSING[@]})); then
    echo; echo "Shell setup: add these lines to ~/.zprofile (zsh) or ~/.bash_profile (bash):"
    printf '  %s\n' "${MISSING[@]}"
fi
for f in "${SHELL_FILES[@]}"; do
    [[ -f "$f" ]] || continue
    grep -nE '^[^#]*(source|\.)[[:space:]]+[^[:space:]]*/bin/activate' "$f" | grep -vF "$VENV/bin/activate" \
        | sed "s|^|WARNING: $f:|; s|\$| (another venv; change it to $VENV/bin/activate)|" >&2 || true
done
echo "Models (core_models/ is not in git): $VENV/bin/python $PREREQ_DIR/fetch_core_models.py [--download]"
say "Done (log: $LOG)"
