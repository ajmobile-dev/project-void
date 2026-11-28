#!/usr/bin/env bash
# Build llama.cpp's llama-server (and llama-bench) for this machine.
#
#   BACKEND=cuda    NVIDIA GPU (default if CUDA_ARCH is set or nvidia-smi works)
#   BACKEND=vulkan  any Vulkan GPU, including old Quadros the CUDA toolkit dropped
#   BACKEND=cpu     no GPU (default if nvidia-smi is missing)
#
# Other options (environment variables):
#   LLAMA_DIR=/python/llama.cpp   where to clone and build
#   LLAMA_REF=master              branch, tag or commit to build
#   JOBS=$(nproc)                 parallel compile jobs
#   CUDA_ARCH='75;86;89;120'      GPU architectures to build for, instead of
#                                 reading this machine's GPU from nvidia-smi
#                                 (so no GPU is needed). One build then runs on
#                                 all of them: 75 = T4 (g4dn), 86 = A10G (g5),
#                                 89 = L4/L40S (g6/g6e), 120 = Blackwell (g7/g7e)
#   PORTABLE=1                    CPU code for every x86 variant, chosen at
#                                 startup (default when CUDA_ARCH is set)
#
# Afterwards llama-server and llama-bench are linked into /usr/local/bin.
# Run as root (or a user who can write LLAMA_DIR and /usr/local/bin).
set -euo pipefail

LLAMA_DIR="${LLAMA_DIR:-/python/llama.cpp}"
LLAMA_REF="${LLAMA_REF:-master}"
JOBS="${JOBS:-$(nproc)}"
say() { printf '\n=== %s ===\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

[[ -f /etc/profile.d/cuda.sh ]] && source /etc/profile.d/cuda.sh

if [[ -z "${BACKEND:-}" ]]; then
    if [[ -n "${CUDA_ARCH:-}" ]] || { command -v nvidia-smi >/dev/null && nvidia-smi >/dev/null 2>&1; }; then
        BACKEND=cuda
    else
        BACKEND=cpu
    fi
fi
# PORTABLE=1: build CPU code for every x86 variant and choose at startup, so one
# image runs on any instance's CPU. Default: on when CUDA_ARCH is given (an
# image build), off otherwise (tuned to this machine's CPU).
if [[ -z "${PORTABLE:-}" ]]; then
    if [[ -n "${CUDA_ARCH:-}" ]]; then PORTABLE=1; else PORTABLE=0; fi
fi
say "Backend: $BACKEND, portable CPU code: $PORTABLE, source: $LLAMA_DIR ($LLAMA_REF), jobs: $JOBS"

CMAKE_ARGS=(-DCMAKE_BUILD_TYPE=Release -DLLAMA_CURL=OFF)
if [[ "$PORTABLE" == 1 ]]; then
    CMAKE_ARGS+=(-DGGML_NATIVE=OFF -DGGML_BACKEND_DL=ON -DGGML_CPU_ALL_VARIANTS=ON)
else
    CMAKE_ARGS+=(-DGGML_NATIVE=ON)
fi
case "$BACKEND" in
    cuda)
        command -v nvcc >/dev/null || die "nvcc not found; run setup2-projectreqs.sh first"
        if [[ -n "${CUDA_ARCH:-}" ]]; then
            ARCH="$CUDA_ARCH"
            echo "CUDA architectures (from CUDA_ARCH): $ARCH"
        else
            command -v nvidia-smi >/dev/null && nvidia-smi >/dev/null 2>&1 \
                || die "no working nvidia-smi; set CUDA_ARCH, for example CUDA_ARCH='75;86;89;120'"
            ARCH="$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader | head -1 | tr -d '.[:space:]')"
            [[ -n "$ARCH" ]] || die "could not read the GPU's compute capability from nvidia-smi"
            echo "GPU: $(nvidia-smi --query-gpu=name --format=csv,noheader | head -1), CUDA architecture sm_$ARCH"
        fi
        CMAKE_ARGS+=(-DGGML_CUDA=ON "-DCMAKE_CUDA_ARCHITECTURES=$ARCH"
                     "-DCMAKE_CUDA_FLAGS=-allow-unsupported-compiler")
        ;;
    vulkan)
        command -v dnf >/dev/null && dnf -y install vulkan-headers vulkan-loader-devel glslc spirv-headers-devel || true
        CMAKE_ARGS+=(-DGGML_VULKAN=ON)
        ;;
    cpu) ;;
    *) die "unknown BACKEND '$BACKEND' (use cuda, vulkan or cpu)" ;;
esac

say "Getting the source"
if [[ -d "$LLAMA_DIR/.git" ]]; then
    git -C "$LLAMA_DIR" fetch --depth 1 origin "$LLAMA_REF"
    git -C "$LLAMA_DIR" checkout -q FETCH_HEAD
else
    mkdir -p "$(dirname "$LLAMA_DIR")"
    git clone --depth 1 --branch "$LLAMA_REF" https://github.com/ggml-org/llama.cpp.git "$LLAMA_DIR"
fi
echo "commit: $(git -C "$LLAMA_DIR" rev-parse --short HEAD)"

say "Configuring"
cmake -S "$LLAMA_DIR" -B "$LLAMA_DIR/build-$BACKEND" "${CMAKE_ARGS[@]}"

say "Building llama-server and llama-bench (CUDA builds take a while)"
cmake --build "$LLAMA_DIR/build-$BACKEND" --config Release -j "$JOBS" --target llama-server llama-bench

for bin in llama-server llama-bench; do
    # as a normal user (setup-prereqs-*.sh builds as the repo owner), link with sudo
    ln -sf "$LLAMA_DIR/build-$BACKEND/bin/$bin" "/usr/local/bin/$bin" 2>/dev/null \
        || sudo ln -sf "$LLAMA_DIR/build-$BACKEND/bin/$bin" "/usr/local/bin/$bin"
done

say "Done"
llama-server --version 2>&1 | tail -n 3 || true
cat <<EOF

llama-server is at /usr/local/bin/llama-server (built in $LLAMA_DIR/build-$BACKEND).
Start it with your model, for example:
  llama-server -m /python/core_models/gguf/<model>.gguf -ngl 99 -fa on -c 8192 --jinja --port 8080
EOF
