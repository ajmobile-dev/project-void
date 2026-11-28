#!/usr/bin/env bash
# Shared functions for the Project Void prerequisite installers (sourced, not run).
#
#   setup-prereqs.sh             picks the right installer for this machine
#   setup-prereqs-nvidia-ec2.sh  EC2 G series (g4dn, g5, g6, g6e, g7, g7e) and other NVIDIA Linux hosts
#   setup-prereqs-cpu-x86_64.sh  Linux x86-64 without an NVIDIA GPU (Fedora or Ubuntu)
#   setup-prereqs-apple.sh       macOS on Apple silicon
#
# The package lists are the prereqs-*.txt files next to this script. Torch goes in first
# (prereqs-torch.txt, from the index that matches the hardware) and is then passed as a
# constraint to every later layer, so nothing can replace the CUDA, CPU or Apple build.
#
# Author: Luther (Claude, Claude Code), 2026-11-27, from every setup script in bin/ (see
# prerequired_scripts/instructions.txt) and Sam's EC2 setup (setup1-sysreqs.sh, setup2-projectreqs.sh).

PREREQ_DIR="${PREREQ_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}"
REPO="${REPO:-$(cd "$PREREQ_DIR/.." && pwd)}"
PYTHON="${PYTHON:-python3.12}"
VENV="${VENV:-$REPO/.venv}"
PROFILE="${PROFILE:-full}"          # full: everything; broker: core packages only (no torch, Sam's broker rule)
FRESH="${FRESH:-0}"                 # 1: delete and recreate the venv first
SKIP_SYSTEM="${SKIP_SYSTEM:-0}"     # 1: don't install OS packages (no sudo needed)
SKIP_LLAMA_SERVER="${SKIP_LLAMA_SERVER:-0}"  # 1: don't build llama.cpp's llama-server
SKIP_DLIB="${SKIP_DLIB:-0}"         # 1: skip face_recognition (dlib takes 5-15 minutes to compile)
WITH_DITTO="${WITH_DITTO:-0}"       # 1: clone ditto-talkinghead into DITTO_ROOT (LP_voice2face.py)
DITTO_ROOT="${DITTO_ROOT:-$REPO/ditto-talkinghead}"
DITTO_WEIGHTS="${DITTO_WEIGHTS:-0}" # 1: also download Ditto's checkpoints from Hugging Face (several GB)
WITH_CHATTERBOX="${WITH_CHATTERBOX:-0}"   # 1: chatterbox-tts in its own venv (it pins torch 2.6)
CHATTERBOX_VENV="${CHATTERBOX_VENV:-$REPO/.venv-chatterbox}"
WITH_TENSORFLOW="${WITH_TENSORFLOW:-0}"   # 1: tensorflow + deepface (bin/webcam_recognizer only)
WITH_STABLE_AUDIO="${WITH_STABLE_AUDIO:-0}"  # 1: clone and install Stability-AI/stable-audio-3 (not on PyPI)
JOBS="${JOBS:-$( (nproc || sysctl -n hw.ncpu) 2>/dev/null || echo 4)}"

say()  { printf '\n=== %s ===\n' "$*"; }
note() { printf 'NOTE: %s\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
die()  { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

# Run a command as root: directly when we are root, through sudo otherwise.
as_root() {
    if [[ $EUID -eq 0 ]]; then "$@"; else sudo "$@"; fi
}

start_log() {  # start_log NAME: copy all output to a log file
    local dir
    if [[ $EUID -eq 0 ]]; then dir=/var/log; else dir="${XDG_STATE_HOME:-$HOME/.local/state}/void-prereqs"; fi
    mkdir -p "$dir"
    LOG="$dir/$1-$(date +%Y%m%d-%H%M%S).log"
    exec > >(tee -a "$LOG") 2>&1
    echo "log: $LOG"
}

# Requirement lines without comments (pip accepts trailing comments, uv and grep users may not).
req_lines() { grep -hvE '^\s*(#|$)' "$@" | sed -E 's/[[:space:]]+#.*$//'; }

torch_constraints() {  # a constraints file with exactly the torch versions this run installed
    TORCH_CONSTRAINTS="$(mktemp -t void-torch-XXXXXX.txt)"
    req_lines "$PREREQ_DIR/prereqs-torch.txt" > "$TORCH_CONSTRAINTS"
}

ensure_venv() {
    command -v "$PYTHON" >/dev/null || die "$PYTHON not found (install it or set PYTHON=...)"
    "$PYTHON" -c 'import sys; sys.exit(0 if (3, 12) <= sys.version_info[:2] < (3, 13) else 1)' \
        || warn "$PYTHON is $("$PYTHON" -V 2>&1); the stack is pinned for Python 3.12 (RealtimeSTT needs < 3.13)"
    if [[ "$FRESH" == 1 && -d "$VENV" ]]; then
        say "FRESH=1: removing $VENV"
        rm -rf "${VENV:?}"
    fi
    if [[ -L "$VENV" && ! -e "$VENV" ]]; then  # a link to a deleted venv (the Mac's old .venv -> _venv3.12)
        note "$VENV is a broken link to $(readlink "$VENV"); replacing it with a real venv"
        rm -f "$VENV"
    fi
    if [[ ! -x "$VENV/bin/python" ]]; then
        say "Creating the venv $VENV ($("$PYTHON" -V 2>&1))"
        "$PYTHON" -m venv "$VENV"
    fi
    PY="$VENV/bin/python"
    "$PY" -m pip install -q --upgrade pip wheel
}

pip_layer() {  # pip_layer "label" [pip args...] -r file ...: one layer, torch held fixed
    local label="$1"; shift
    say "pip: $label"
    "$PY" -m pip install --upgrade-strategy only-if-needed -c "$TORCH_CONSTRAINTS" "$@"
}

install_torch() {  # install_torch INDEX_URL_OR_EMPTY
    say "PyTorch ($(req_lines "$PREREQ_DIR/prereqs-torch.txt" | tr '\n' ' '))${1:+from $1}"
    if [[ -n "${1:-}" ]]; then
        "$PY" -m pip install --index-url "$1" --extra-index-url https://pypi.org/simple -r "$PREREQ_DIR/prereqs-torch.txt"
    else
        "$PY" -m pip install -r "$PREREQ_DIR/prereqs-torch.txt"
    fi
}

install_python_stack() {  # install_python_stack PLATFORM_FILE [EXTRA_FILE...]
    torch_constraints
    if [[ "$PROFILE" == broker ]]; then
        pip_layer "core (PROFILE=broker: core packages only)" -r "$PREREQ_DIR/prereqs-core.txt"
        return 0
    fi
    # One resolution for every layer: installed one layer at a time, a later layer can quietly break an
    # earlier one (coqui-tts -> tensorboard pulls protobuf 7, which grpcio-status in core does not allow).
    local f reqs=(-r "$PREREQ_DIR/prereqs-core.txt" -r "$PREREQ_DIR/prereqs-media.txt" -r "$PREREQ_DIR/prereqs-ml.txt")
    for f in "$@"; do reqs+=(-r "$f"); done
    pip_layer "core, media/speech/UI, machine learning, $(for f in "$@"; do basename "$f" .txt; done | tr '\n' ' ')" "${reqs[@]}"
    say "pip: --no-deps packages"
    "$PY" -m pip install --no-deps -r "$PREREQ_DIR/prereqs-nodeps.txt"
    if [[ "$SKIP_DLIB" != 1 ]]; then
        # dlib enables CUDA whenever it finds a CUDA toolkit, even on a machine with no GPU (zeus has
        # /usr/local/cuda-13): face_recognition then fails at import. Each installer sets DLIB_USE_CUDA
        # (dlib passes DLIB_* variables to CMake); --no-cache-dir so a wheel built the other way is not reused.
        say "pip: face_recognition (compiles dlib, DLIB_USE_CUDA=${DLIB_USE_CUDA:-0}: 5-15 minutes)"
        DLIB_USE_CUDA="${DLIB_USE_CUDA:-0}" "$PY" -m pip install --no-cache-dir --upgrade-strategy only-if-needed \
            -c "$TORCH_CONSTRAINTS" -r "$PREREQ_DIR/prereqs-git.txt" dlib face_recognition
    else
        note "SKIP_DLIB=1: face_recognition not installed"
    fi
    if [[ "$WITH_TENSORFLOW" == 1 ]]; then
        pip_layer "tensorflow + deepface (WITH_TENSORFLOW=1)" tensorflow tf-keras deepface
    fi
}

build_llama_cpp_python() {  # build_llama_cpp_python "CMAKE_ARGS"
    say "llama-cpp-python, built for this machine (CMAKE_ARGS=$1)"
    CMAKE_ARGS="$1" FORCE_CMAKE=1 CMAKE_BUILD_PARALLEL_LEVEL="$JOBS" \
        "$PY" -m pip install --no-cache-dir --force-reinstall --no-deps --no-binary llama-cpp-python llama-cpp-python
    # its pure-Python dependencies, without touching torch or numpy
    "$PY" -m pip install --upgrade-strategy only-if-needed -c "$TORCH_CONSTRAINTS" llama-cpp-python
}

build_llama_server() {  # build_llama_server BACKEND [extra env...]: Sam's bin/build_llama_cpp.sh
    [[ "$SKIP_LLAMA_SERVER" == 1 ]] && { note "SKIP_LLAMA_SERVER=1: llama-server not built"; return 0; }
    [[ -x "$REPO/bin/build_llama_cpp.sh" || -f "$REPO/bin/build_llama_cpp.sh" ]] || { warn "bin/build_llama_cpp.sh missing"; return 0; }
    say "llama.cpp llama-server ($1) with bin/build_llama_cpp.sh"
    local backend="$1"; shift
    env BACKEND="$backend" LLAMA_DIR="${LLAMA_DIR:-$REPO/llama.cpp}" JOBS="$JOBS" "$@" bash "$REPO/bin/build_llama_cpp.sh"
}

clone_ditto() {
    [[ "$WITH_DITTO" == 1 ]] || return 0
    say "Ditto talking head in $DITTO_ROOT"
    if [[ -d "$DITTO_ROOT/.git" ]]; then
        git -C "$DITTO_ROOT" pull --ff-only || warn "could not update $DITTO_ROOT"
    else
        git clone https://github.com/antgroup/ditto-talkinghead.git "$DITTO_ROOT"
    fi
    if [[ "$DITTO_WEIGHTS" == 1 ]]; then
        "$VENV/bin/hf" download digital-avatar/ditto-talkinghead --local-dir "$DITTO_ROOT/checkpoints" \
            || warn "Ditto checkpoint download failed (log in with: hf auth login)"
    else
        note "Ditto checkpoints not downloaded (DITTO_WEIGHTS=1, or: hf download digital-avatar/ditto-talkinghead --local-dir $DITTO_ROOT/checkpoints)"
    fi
}

install_stable_audio() {
    [[ "$WITH_STABLE_AUDIO" == 1 ]] || return 0
    say "stable-audio-3 (git, WITH_STABLE_AUDIO=1)"
    local dir="$REPO/stable-audio-3"
    [[ -d "$dir/.git" ]] || git clone https://github.com/Stability-AI/stable-audio-3.git "$dir"
    pip_layer "stable-audio-3" -e "$dir"
}

install_chatterbox() {  # its own venv: chatterbox-tts pins torch 2.6, transformers 5.2, diffusers 0.29
    [[ "$WITH_CHATTERBOX" == 1 ]] || return 0
    say "chatterbox-tts in its own venv $CHATTERBOX_VENV (bin/chatterbox_inference)"
    [[ -x "$CHATTERBOX_VENV/bin/python" ]] || "$PYTHON" -m venv "$CHATTERBOX_VENV"
    "$CHATTERBOX_VENV/bin/python" -m pip install -q --upgrade pip
    "$CHATTERBOX_VENV/bin/python" -m pip install "$@" chatterbox-tts
}

# Import every module the code uses and report what is missing. Never fails the run: a summary is printed.
verify_imports() {  # verify_imports PLATFORM (nvidia | cpu | apple)
    say "Checking installed requirements (pip check)"
    "$PY" -m pip check 2>&1 | head -20 || true
    say "Checking imports in $VENV"
    "$PY" - "$1" "$PROFILE" <<'EOF'
import importlib, sys, warnings
warnings.filterwarnings("ignore")
platform, profile = sys.argv[1], sys.argv[2]
core = ["Pyro5", "serpent", "requests", "numpy", "scipy", "colorama", "termcolor", "tqdm", "psutil", "pytz", "pydantic",
        "anyio", "aiofiles", "watchfiles", "filetype", "genson", "jproperties", "dicttoxml", "numerize", "pympler",
        "multiprocess", "traits", "anthropic", "openai", "google.genai", "grpc_status", "mcp", "boto3", "botocore",
        "huggingface_hub", "fastapi", "uvicorn", "flask", "bs4", "feedparser", "trafilatura", "selenium", "fitz",
        "docx", "pandas", "pyarrow", "yt_dlp", "psycopg", "psycopg2", "aioharmony", "pyatv", "amcrest", "pytest"]
full = ["torch", "torchvision", "torchaudio", "transformers", "tokenizers", "safetensors", "accelerate", "peft", "trl",
        "datasets", "diffusers", "sentence_transformers", "speechbrain", "pyannote.audio", "insightface", "onnx",
        "onnxruntime", "gguf", "matplotlib", "llama_cpp", "PIL", "pillow_avif", "av", "imageio", "cv2",
        "cv2_enumerate_cameras", "turbojpeg", "trimesh", "skimage", "OpenGL", "glfw", "imgui_bundle", "PyQt6",
        "PySide6", "pygame", "pynput", "sounddevice", "soundfile", "soundcard", "soxr", "pydub", "noisereduce",
        "librosa", "webrtcvad", "pywhispercpp", "sherpa_onnx", "RealtimeSTT", "pocket_tts", "TTS", "tyro",
        "pykalman", "omegaconf", "einops", "mediapipe"]
extra = {"nvidia": ["bitsandbytes", "tensorrt", "cuda", "polygraphy", "pynvml", "pulsectl", "alsaaudio", "gi"],
         "cpu": ["pulsectl", "alsaaudio", "gi"], "apple": []}
optional = ["face_recognition", "tensorflow", "deepface", "stable_audio_3"]
names = core + ([] if profile == "broker" else full + extra.get(platform, []))
ok, bad = [], []
for name in names:
    try:
        importlib.import_module(name); ok.append(name)
    except Exception as exc:  # report every failure, keep going
        bad.append(f"{name}: {type(exc).__name__}: {str(exc).splitlines()[0][:120] if str(exc) else ''}")
opt = []
for name in optional:
    try:
        importlib.import_module(name); opt.append(f"{name}=yes")
    except Exception:
        opt.append(f"{name}=no")
try:
    import torch
    dev = "cuda" if torch.cuda.is_available() else ("mps" if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available() else "cpu")
    print(f"torch {torch.__version__}: device={dev}" + (f" ({torch.cuda.get_device_name(0)}, arch list {torch.cuda.get_arch_list()})" if dev == "cuda" else ""))
except Exception:
    pass
print(f"imports OK: {len(ok)}/{len(names)}   optional: {' '.join(opt)}")
for line in bad:
    print("  MISSING", line)
EOF
}

write_env_file_hint() {
    cat <<EOF

Environment: bin/write_ajmobile_env.sh (Linux, as root) writes /etc/profile.d/ajmobile_env.sh with
PYTHONPATH=$REPO/custom_libs, PATH, DELORES_DOCUMENTS_DIR=$REPO/documents and LLAMA_SERVER_URL,
and makes interactive shells activate $VENV.

Models: core_models/ is not in git. To see what is missing on this machine and fetch it from Hugging Face:
  $VENV/bin/python $PREREQ_DIR/fetch_core_models.py             (report)
  $VENV/bin/python $PREREQ_DIR/fetch_core_models.py --download  (CodeGemma needs: hf auth login)
EOF
}
