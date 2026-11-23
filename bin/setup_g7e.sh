#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Project Delores — Unified One-Shot Fedora 45 Blackwell Installer
# Merges: Gemma-4 (llama-cpp-python) + XTTS-v2 (coqui-tts) + Pyro5 +
#         Ditto TalkingHead (TensorRT 11.2+ Native 5D GridSample, Zero Plugins)
#
# Target: Fedora 45, Python 3.12, CUDA 13.x, NVIDIA Blackwell (g7e.2xlarge / g7.2xlarge)
# Note  : Does NOT modify /etc environment files. Wipes & rebuilds /python/.venv cleanly.
#
# Usage:
#   ./setup_g7e_unified.sh [--keep-venv] [--force-rebuild] [--test-img /path/face.jpg] [--no-bench]
# ==============================================================================

PY_VER="3.12"
VENV_DIR="${VENV_DIR:-/python/.venv}"
DITTO_ROOT="${DITTO_ROOT:-/python/ditto-talkinghead}"
CUSTOM_LIBS_DIR="${CUSTOM_LIBS_DIR:-/python/custom_libs}"
TRT_OUT_DIR="${TRT_OUT_DIR:-${DITTO_ROOT}/checkpoints/ditto_trt_custom}"
ONNX_DIR="${DITTO_ROOT}/checkpoints/ditto_onnx"
ONLINE_CFG="${DITTO_ROOT}/checkpoints/ditto_cfg/v0.4_hubert_cfg_trt_online.pkl"

KEEP_VENV=0
FORCE_REBUILD=0
TEST_IMG="${DITTO_ROOT}/example/image.png"
RUN_BENCH=1

while [[ $# -gt 0 ]]; do
    case "$1" in
        3.*)             PY_VER="$1"; shift ;;  # Optional positional Python version (e.g. 3.12)
        --keep-venv)     KEEP_VENV=1; shift ;;
        --install-trt)   shift ;;               # Accepted for CLI compatibility
        --force-rebuild) FORCE_REBUILD=1; shift ;;
        --no-bench)      RUN_BENCH=0; shift ;;
        --test-img)      TEST_IMG="${2:-}"; RUN_BENCH=1; shift 2 ;;
        -h|--help)
            echo "Usage: $0 [3.12] [--keep-venv] [--force-rebuild] [--test-img /path/to/face.jpg] [--no-bench]"
            exit 0
            ;;
        *)
            echo "[ERROR] Unknown argument: $1" >&2
            exit 1
            ;;
    esac
done

SUDO=""
if [[ "${EUID}" -ne 0 ]]; then
    SUDO="sudo"
fi

# Make sure nvcc is reachable in this script's subshell without altering /etc
export PATH="/usr/local/cuda/bin:${PATH}"
export LD_LIBRARY_PATH="/usr/local/cuda/lib64${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH}}"

echo "=== [1/9] Installing Fedora 45 System & Multimedia Dependencies (Auto-Resolving Conflicts) ==="
DNF_FLAGS=(-y --allowerasing --setopt=install_weak_deps=False)
if dnf install --help 2>&1 | grep -q -- "--skip-unavailable"; then
    DNF_FLAGS+=(--skip-unavailable)
else
    DNF_FLAGS+=(--skip-broken)
fi

$SUDO dnf install "${DNF_FLAGS[@]}" \
    git git-lfs curl ca-certificates gcc gcc-c++ make cmake ninja-build pkgconf-pkg-config \
    openblas-devel libsndfile turbojpeg-devel \
    "python${PY_VER}" "python${PY_VER}-devel" \
    mesa-libGL mesa-libGL-devel mesa-libEGL mesa-libEGL-devel mesa-libGLES \
    libglvnd-opengl libglvnd-egl libglvnd-gles libglvnd-devel \
    glib2 libSM libXext libXrender || true

# Resolve FFmpeg cleanly (prefer full RPM Fusion ffmpeg over ffmpeg-free; never fail on swap)
if ! $SUDO dnf install -y --allowerasing ffmpeg ffmpeg-devel 2>/dev/null; then
    $SUDO dnf install "${DNF_FLAGS[@]}" ffmpeg-free ffmpeg-free-devel || true
fi
git lfs install --system 2>/dev/null || git lfs install || true

echo ""
echo "=== [2/9] Verifying GPU, CUDA Compiler (nvcc), & Python ${PY_VER} ==="
if ! command -v nvcc >/dev/null 2>&1; then
    echo "[ERROR] nvcc not found in PATH or /usr/local/cuda/bin. Install cuda-toolkit first." >&2
    exit 1
fi
if ! command -v "python${PY_VER}" >/dev/null 2>&1; then
    echo "[ERROR] python${PY_VER} not found after dnf install." >&2
    exit 1
fi

GPU_NAME="$(nvidia-smi --query-gpu=name --format=csv,noheader | head -n1)"
COMPUTE_CAP="$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader | head -n1)"
SM_ARCH="${COMPUTE_CAP//./}"
SM_ARCH="${SM_ARCH:-120}"
CUDA_VER="$(nvidia-smi | grep -oE 'CUDA Version:[[:space:]]*[0-9.]+' | grep -oE '[0-9.]+' | head -n1 || echo '13.x')"

echo "  GPU         : ${GPU_NAME} (sm_${SM_ARCH})"
echo "  CUDA Driver : ${CUDA_VER}"
echo "  NVCC        : $(nvcc --version | tail -n1)"
echo "  Python      : $("python${PY_VER}" --version)"

echo ""
echo "=== [3/9] Initializing Clean Virtual Environment (${VENV_DIR}) ==="
$SUDO mkdir -p "$(dirname "${VENV_DIR}")" "${CUSTOM_LIBS_DIR}"
if [[ "${KEEP_VENV}" -eq 0 && -d "${VENV_DIR}" ]]; then
    echo "  Wiping existing ${VENV_DIR}..."
    $SUDO rm -rf "${VENV_DIR}"
fi
if [[ ! -x "${VENV_DIR}/bin/python" ]]; then
    "python${PY_VER}" -m venv "${VENV_DIR}"
fi

VENV_PY="${VENV_DIR}/bin/python"
VENV_PIP=("${VENV_PY}" -m pip)

"${VENV_PIP[@]}" install --no-cache-dir --upgrade pip setuptools wheel scikit-build-core cmake ninja

echo ""
echo "=== [4/9] Installing PyTorch CUDA Wheels for Blackwell (sm_${SM_ARCH}) ==="
TORCH_OK=0
for idx in cu134 cu130 cu128; do
    echo "  Trying PyTorch wheel index: ${idx} ..."
    if "${VENV_PIP[@]}" install --no-cache-dir --upgrade \
        torch torchvision torchaudio \
        --index-url "https://download.pytorch.org/whl/${idx}" && \
       "${VENV_PY}" -c "import torch, sys; sys.exit(0 if torch.cuda.is_available() else 1)"; then
        echo "  [OK] Installed CUDA PyTorch from ${idx}."
        TORCH_OK=1
        break
    fi
done
if [[ "${TORCH_OK}" -ne 1 ]]; then
    echo "[ERROR] Failed to install CUDA-enabled PyTorch from cu134/cu130/cu128." >&2
    exit 1
fi

# Lock exact PyTorch versions + transformers<5.0.0 so downstream packages never overwrite them
CONSTRAINTS_FILE="/tmp/delores_pip_constraints.txt"
"${VENV_PY}" - <<'PYEOF' > "${CONSTRAINTS_FILE}"
import torch, torchvision, torchaudio
print(f"torch=={torch.__version__}")
print(f"torchvision=={torchvision.__version__}")
print(f"torchaudio=={torchaudio.__version__}")
print("transformers<5.0.0")
PYEOF
echo "  Locked pip constraints:"
sed 's/^/    /' "${CONSTRAINTS_FILE}"

echo ""
echo "=== [5/9] Compiling llama-cpp-python[server] for Blackwell (sm_${SM_ARCH}) ==="
HOST_CXX_ENV=()
if [[ -x /usr/bin/cuda-g++ ]]; then
    HOST_CXX_ENV=(CUDAHOSTCXX=/usr/bin/cuda-g++)
fi
env "${HOST_CXX_ENV[@]}" \
    TORCH_CUDA_ARCH_LIST="${COMPUTE_CAP}" \
    CMAKE_ARGS="-DGGML_CUDA=ON -DGGML_CUDA_FA_ALL_QUANTS=ON -DCMAKE_CUDA_ARCHITECTURES=${SM_ARCH} -DCMAKE_CUDA_FLAGS=-allow-unsupported-compiler" \
    FORCE_CMAKE=1 \
    "${VENV_PIP[@]}" install --no-cache-dir --force-reinstall --no-binary llama-cpp-python \
    -c "${CONSTRAINTS_FILE}" \
    "llama-cpp-python[server]"

echo ""
echo "=== [6/9] Installing XTTS-v2, Pyro5, TensorRT 11, ONNX, & Ditto/Avatar Stack ==="
# Single consolidated resolution pass locked to CUDA PyTorch & transformers<5.0.0
"${VENV_PIP[@]}" install --no-cache-dir -c "${CONSTRAINTS_FILE}" \
    coqui-tts \
    "transformers<5.0.0" \
    Pyro5 \
    serpent \
    tensorrt-cu13 \
    cuda-python \
    onnx \
    onnxruntime-gpu \
    scipy \
    soundfile \
    librosa \
    opencv-python-headless \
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
    PyTurboJPEG \
    PyOpenGL \
    PyOpenGL_accelerate \
    trimesh \
    psycopg2-binary \
    "huggingface_hub[hf_transfer]"

# Ensure unversioned libcudnn.so symlink exists inside venv (for onnxruntime-gpu dlopen)
SITE_PACKAGES="$("${VENV_PY}" -c 'import site; print(site.getsitepackages()[0])')"
CUDNN_LIB="${SITE_PACKAGES}/nvidia/cudnn/lib"
if [[ -d "${CUDNN_LIB}" && ! -e "${CUDNN_LIB}/libcudnn.so" ]]; then
    TARGET_SO="$(ls "${CUDNN_LIB}"/libcudnn.so.9* 2>/dev/null | head -n1 || true)"
    if [[ -n "${TARGET_SO}" ]]; then
        ln -sf "$(basename "${TARGET_SO}")" "${CUDNN_LIB}/libcudnn.so"
    fi
fi

# Add pip-installed TensorRT & NVIDIA wheel shared libs to this script's runtime LD_LIBRARY_PATH
EXTRA_LIBS="$("${VENV_PY}" - <<'PYEOF'
import os, glob, site
dirs = []
for sp in site.getsitepackages():
    for pattern in ("tensorrt_libs", "nvidia/*/lib"):
        for d in glob.glob(os.path.join(sp, pattern)):
            if os.path.isdir(d):
                dirs.append(os.path.realpath(d))
seen = []
for d in dirs:
    if d not in seen:
        seen.append(d)
print(":".join(seen))
PYEOF
)"
if [[ -n "${EXTRA_LIBS}" ]]; then
    export LD_LIBRARY_PATH="${EXTRA_LIBS}:${LD_LIBRARY_PATH}"
fi

echo ""
echo "=== [7/9] Setting Up Ditto Repo, Checkpoints, .pth Paths, & TensorRT 11 Wrapper ==="
if [[ ! -d "${DITTO_ROOT}/.git" ]]; then
    rm -rf "${DITTO_ROOT}"
    git clone https://github.com/antgroup/ditto-talkinghead.git "${DITTO_ROOT}"
else
    echo "  Updating existing repo at ${DITTO_ROOT}..."
    git -C "${DITTO_ROOT}" pull --ff-only || true
fi

# Register /python/ditto-talkinghead and /python/custom_libs in every venv site-packages dir
"${VENV_PY}" - "${DITTO_ROOT}" "${CUSTOM_LIBS_DIR}" <<'PYEOF'
import os, site, sys
ditto_root, custom_libs = sys.argv[1], sys.argv[2]
for sp in site.getsitepackages():
    if os.path.isdir(sp):
        pth = os.path.join(sp, "delores_ditto_paths.pth")
        with open(pth, "w", encoding="utf-8") as f:
            f.write(f"{ditto_root}\n{custom_libs}\n")
        print(f"  [PTH] Wrote {pth}")
PYEOF

# Download ditto_cfg, ditto_onnx (for TRT 11 builds), and ditto_pytorch (skips Ampere TRT engines)
export HF_HUB_ENABLE_HF_TRANSFER=1
DITTO_ROOT="${DITTO_ROOT}" "${VENV_PY}" - <<'PYEOF'
import os
from huggingface_hub import snapshot_download

ditto_root = os.environ["DITTO_ROOT"]
ckpt_dir = os.path.join(ditto_root, "checkpoints")
os.makedirs(ckpt_dir, exist_ok=True)
print(f"  Syncing digital-avatar/ditto-talkinghead (cfg + onnx + pytorch) -> {ckpt_dir} ...")
snapshot_download(
    repo_id="digital-avatar/ditto-talkinghead",
    local_dir=ckpt_dir,
    allow_patterns=["ditto_cfg/*", "ditto_onnx/*", "ditto_pytorch/**"],
)
PYEOF

# Remove any stale incompatible TRT-8 plugin .so
rm -f "${TRT_OUT_DIR}/libgrid_sample_3d_plugin.so"

# Upgrade core/utils/tensorrt_utils.py for TensorRT 11 + cuda-python 12/13
"${VENV_PY}" - "${DITTO_ROOT}" <<'PYEOF'
import py_compile, shutil, sys
from pathlib import Path

ditto_root = Path(sys.argv[1])
trt_utils = ditto_root / "core/utils/tensorrt_utils.py"
bak = trt_utils.with_suffix(".py.bak.trt8")
if not bak.exists() and trt_utils.is_file():
    shutil.copy2(trt_utils, bak)

trt11_wrapper = r'''import os
import numpy as np
import tensorrt as trt

try:
    from cuda.bindings import runtime as cudart
except ImportError:
    from cuda import cudart


def _cuda_check(err):
    if isinstance(err, tuple):
        err = err[0]
    if err != cudart.cudaError_t.cudaSuccess:
        raise RuntimeError(f"CUDA error: {err}")


class TRTWrapper:
    """TensorRT 10+/11+ drop-in replacement for Ditto's TRTWrapper (execute_async_v3)."""

    def __init__(self, engine_path: str, plugin_path: str = None):
        self.logger = trt.Logger(trt.Logger.ERROR)
        trt.init_libnvinfer_plugins(self.logger, "")

        with open(engine_path, "rb") as f, trt.Runtime(self.logger) as runtime:
            self.engine = runtime.deserialize_cuda_engine(f.read())
        if self.engine is None:
            raise RuntimeError(f"Failed to deserialize TensorRT engine: {engine_path}")

        self.context = self.engine.create_execution_context()
        err, self.stream = cudart.cudaStreamCreate()
        _cuda_check(err)

        self.input_names = []
        self.output_names = []
        self.dtypes = {}
        self.device_buffers = {}
        self.buffer_bytes = {}

        for idx in range(self.engine.num_io_tensors):
            name = self.engine.get_tensor_name(idx)
            mode = self.engine.get_tensor_mode(name)
            dtype = np.dtype(trt.nptype(self.engine.get_tensor_dtype(name)))
            self.dtypes[name] = dtype
            if mode == trt.TensorIOMode.INPUT:
                self.input_names.append(name)
            else:
                self.output_names.append(name)

    def _ensure_device_buffer(self, name: str, nbytes: int) -> int:
        nbytes = max(1, int(nbytes))
        cur = self.buffer_bytes.get(name, 0)
        if cur < nbytes:
            if name in self.device_buffers:
                cudart.cudaFree(self.device_buffers[name])
            err, ptr = cudart.cudaMalloc(nbytes)
            _cuda_check(err)
            self.device_buffers[name] = ptr
            self.buffer_bytes[name] = nbytes
        return self.device_buffers[name]

    def setup(self, input_dict: dict):
        for name in self.input_names:
            arr = np.ascontiguousarray(input_dict[name], dtype=self.dtypes[name])
            self.context.set_input_shape(name, tuple(arr.shape))
            ptr = self._ensure_device_buffer(name, arr.nbytes)
            self.context.set_tensor_address(name, int(ptr))
            _cuda_check(
                cudart.cudaMemcpyAsync(
                    ptr,
                    arr.ctypes.data,
                    arr.nbytes,
                    cudart.cudaMemcpyKind.cudaMemcpyHostToDevice,
                    self.stream,
                )
            )

        out_host = {}
        for name in self.output_names:
            shape = tuple(self.context.get_tensor_shape(name))
            arr = np.empty(shape, dtype=self.dtypes[name])
            ptr = self._ensure_device_buffer(name, arr.nbytes)
            self.context.set_tensor_address(name, int(ptr))
            out_host[name] = (arr, ptr)
        return out_host

    def __call__(self, *args, **kwargs):
        if len(args) == 1 and isinstance(args[0], dict):
            input_dict = args[0]
        elif kwargs:
            input_dict = kwargs
        else:
            input_dict = {
                name: args[i] for i, name in enumerate(self.input_names) if i < len(args)
            }

        out_host = self.setup(input_dict)
        ok = self.context.execute_async_v3(stream_handle=int(self.stream))
        if not ok:
            raise RuntimeError("TensorRT execute_async_v3 returned False")

        results = {}
        for name, (arr, ptr) in out_host.items():
            _cuda_check(
                cudart.cudaMemcpyAsync(
                    arr.ctypes.data,
                    ptr,
                    arr.nbytes,
                    cudart.cudaMemcpyKind.cudaMemcpyDeviceToHost,
                    self.stream,
                )
            )
            results[name] = arr

        _cuda_check(cudart.cudaStreamSynchronize(self.stream))
        return results

    def __del__(self):
        for ptr in getattr(self, "device_buffers", {}).values():
            try:
                cudart.cudaFree(ptr)
            except Exception:
                pass
        if getattr(self, "stream", None) is not None:
            try:
                cudart.cudaStreamDestroy(self.stream)
            except Exception:
                pass
'''
trt_utils.write_text(trt11_wrapper, encoding="utf-8")
py_compile.compile(str(trt_utils), doraise=True)
print(f"  [DONE] Upgraded {trt_utils} (TensorRT 11 execute_async_v3 + cuda-python 12/13)")
PYEOF

echo ""
echo "=== [8/9] Building Blackwell TensorRT 11 Engines (Strongly Typed + TF32 + Native 5D GridSample) ==="
"${VENV_PY}" - "${DITTO_ROOT}" "${ONNX_DIR}" "${TRT_OUT_DIR}" "${ONLINE_CFG}" "${FORCE_REBUILD}" <<'PYEOF'
import os
import pickle
import re
import sys
import time
from pathlib import Path

import onnx
from onnx import helper
import tensorrt as trt

ditto_root = Path(sys.argv[1])
onnx_dir = Path(sys.argv[2])
trt_dir = Path(sys.argv[3])
online_cfg = Path(sys.argv[4])
force_rebuild = bool(int(sys.argv[5]))

trt_dir.mkdir(parents=True, exist_ok=True)
staged_dir = Path("/tmp/ditto_onnx_trt11_staged")
staged_dir.mkdir(parents=True, exist_ok=True)

with open(online_cfg, "rb") as f:
    cfg = pickle.load(f)

expected_engines: set[str] = set()


def _walk_cfg(obj):
    if isinstance(obj, dict):
        for v in obj.values():
            _walk_cfg(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _walk_cfg(v)
    elif isinstance(obj, str) and obj.endswith(".engine"):
        expected_engines.add(os.path.basename(obj))


_walk_cfg(cfg)

onnx_files = sorted(onnx_dir.glob("*.onnx"))
onnx_by_stem = {p.stem: p for p in onnx_files}

print(f"  TensorRT    : {trt.__version__}")
print(f"  Found {len(onnx_files)} ONNX files in {onnx_dir}")
print(f"  Config expects {len(expected_engines)} engines: {sorted(expected_engines)}")


def _map_engine_to_onnx(engine_name: str) -> Path | None:
    stem = engine_name[:-len(".engine")]
    candidates = [stem]
    for suf in ("_fp16", "_fp32"):
        if stem.endswith(suf):
            candidates.append(stem[:-len(suf)])
    for c in candidates:
        if c in onnx_by_stem:
            return onnx_by_stem[c]
    if stem.startswith("hubert"):
        for k, p in onnx_by_stem.items():
            if "hubert" in k:
                return p
    return None


def _normalize_gridsample3d_onnx(src_path: Path) -> Path:
    model = onnx.load(str(src_path))
    modified = False
    mode_int_map = {0: "linear", 1: "nearest", 2: "cubic"}
    pad_int_map = {0: "zeros", 1: "border", 2: "reflection"}

    for node in model.graph.node:
        op_low = node.op_type.lower()
        if "gridsample" not in op_low and "grid_sample" not in op_low:
            continue

        orig_op = node.op_type
        orig_domain = node.domain
        attrs = {}
        for a in node.attribute:
            if a.type == onnx.AttributeProto.INT:
                attrs[a.name] = a.i
            elif a.type == onnx.AttributeProto.STRING:
                attrs[a.name] = a.s.decode("utf-8", errors="ignore")
            elif a.type == onnx.AttributeProto.FLOAT:
                attrs[a.name] = a.f

        raw_mode = attrs.get("mode", attrs.get("interpolation_mode", "linear"))
        if isinstance(raw_mode, int):
            mode = mode_int_map.get(raw_mode, "linear")
        else:
            mode = "linear" if str(raw_mode).lower() in ("bilinear", "trilinear", "linear") else str(raw_mode).lower()

        raw_pad = attrs.get("padding_mode", "zeros")
        if isinstance(raw_pad, int):
            padding_mode = pad_int_map.get(raw_pad, "zeros")
        else:
            padding_mode = str(raw_pad).lower()

        align_corners = int(attrs.get("align_corners", 0))

        node.op_type = "GridSample"
        node.domain = ""
        del node.attribute[:]
        node.attribute.extend([
            helper.make_attribute("mode", mode),
            helper.make_attribute("padding_mode", padding_mode),
            helper.make_attribute("align_corners", align_corners),
        ])
        modified = True
        print(
            f"    [ONNX->TRT11] Normalized '{node.name}': "
            f"{orig_op} (domain='{orig_domain}') -> opset-20 GridSample "
            f"(mode={mode}, padding_mode={padding_mode}, align_corners={align_corners})"
        )

    if not modified:
        return src_path

    default_opset = None
    for imp in model.opset_import:
        if imp.domain in ("", "ai.onnx"):
            default_opset = imp
            break
    if default_opset is None:
        imp = model.opset_import.add()
        imp.domain = ""
        imp.version = 20
    elif default_opset.version < 20:
        print(f"    [ONNX->TRT11] Bumped ai.onnx opset {default_opset.version} -> 20")
        default_opset.version = 20

    kept_imports = [
        imp for imp in model.opset_import
        if imp.domain in ("", "ai.onnx", "ai.onnx.ml")
    ]
    del model.opset_import[:]
    model.opset_import.extend(kept_imports)

    out_path = staged_dir / src_path.name
    onnx.save(model, str(out_path))
    return out_path


def _parse_cvt_shape_hints() -> dict[str, dict[str, tuple[int, ...]]]:
    cvt_py = ditto_root / "scripts/cvt_onnx_to_trt.py"
    hints: dict[str, dict[str, tuple[int, ...]]] = {}
    if not cvt_py.is_file():
        return hints
    txt = cvt_py.read_text(encoding="utf-8", errors="ignore")
    for key in ("minShapes", "optShapes", "maxShapes"):
        for m in re.finditer(rf"--{key}=([^\s\"']+)", txt):
            for item in m.group(1).split(","):
                if ":" not in item:
                    continue
                tname, dims_s = item.split(":", 1)
                if "x" not in dims_s:
                    continue
                try:
                    dims = tuple(int(x) for x in dims_s.split("x"))
                except ValueError:
                    continue
                hints.setdefault(tname, {})[key] = dims
    return hints


shape_hints = _parse_cvt_shape_hints()


def _infer_dynamic_profile(onnx_name: str, inp_name: str, shape: tuple[int, ...]):
    if inp_name in shape_hints and all(
        k in shape_hints[inp_name] for k in ("minShapes", "optShapes", "maxShapes")
    ):
        h = shape_hints[inp_name]
        if len(h["optShapes"]) == len(shape):
            return h["minShapes"], h["optShapes"], h["maxShapes"]

    low_model = onnx_name.lower()
    mins, opts, maxs = [], [], []
    rank = len(shape)

    for axis, d in enumerate(shape):
        if d > 0:
            mins.append(d); opts.append(d); maxs.append(d)
            continue
        if axis == 0 and ("hubert" not in low_model or rank > 1):
            mins.append(1); opts.append(1); maxs.append(4)
        elif "hubert" in low_model:
            mins.append(640); opts.append(6480); maxs.append(160000)
        elif "lmdm" in low_model:
            mins.append(1); opts.append(80); maxs.append(256)
        elif "det" in low_model or "blaze" in low_model:
            mins.append(1); opts.append(1); maxs.append(2)
        else:
            mins.append(1); opts.append(1); maxs.append(8)

    return tuple(mins), tuple(opts), tuple(maxs)


def _build_engine_trt11(onnx_path: Path, engine_path: Path) -> None:
    build_onnx = _normalize_gridsample3d_onnx(onnx_path)
    logger = trt.Logger(trt.Logger.WARNING)
    trt.init_libnvinfer_plugins(logger, "")

    builder = trt.Builder(logger)
    network = builder.create_network(0)
    parser = trt.OnnxParser(network, logger)

    if not parser.parse_from_file(str(build_onnx)):
        errs = [str(parser.get_error(i)) for i in range(parser.num_errors)]
        raise RuntimeError(f"ONNX parse failed for {onnx_path.name}:\n  " + "\n  ".join(errs))

    config = builder.create_builder_config()
    config.set_memory_pool_limit(trt.MemoryPoolType.WORKSPACE, 4 << 30)
    if hasattr(trt.BuilderFlag, "TF32"):
        config.set_flag(trt.BuilderFlag.TF32)

    has_dynamic = any(
        any(d < 0 for d in network.get_input(i).shape)
        for i in range(network.num_inputs)
    )
    if has_dynamic:
        profile = builder.create_optimization_profile()
        for i in range(network.num_inputs):
            inp = network.get_input(i)
            shp = tuple(inp.shape)
            if any(d < 0 for d in shp):
                mn, op, mx = _infer_dynamic_profile(onnx_path.name, inp.name, shp)
                print(f"    [PROFILE] {inp.name}: min={mn} opt={op} max={mx}")
                profile.set_shape(inp.name, mn, op, mx)
            else:
                profile.set_shape(inp.name, shp, shp, shp)
        config.add_optimization_profile(profile)

    t0 = time.perf_counter()
    serialized = builder.build_serialized_network(network, config)
    if serialized is None:
        raise RuntimeError(f"TensorRT build_serialized_network returned None for {onnx_path.name}")

    engine_path.write_bytes(bytes(serialized))
    dt = time.perf_counter() - t0
    sz_mb = engine_path.stat().st_size / (1024 * 1024)
    print(f"  [BUILT] {engine_path.name} ({sz_mb:.1f} MB) in {dt:.1f}s")


missing_sources = []
for eng_name in sorted(expected_engines):
    eng_path = trt_dir / eng_name
    if eng_path.is_file() and not force_rebuild:
        print(f"  [SKIP]  Already exists: {eng_name}")
        continue
    src_onnx = _map_engine_to_onnx(eng_name)
    if src_onnx is None:
        missing_sources.append(eng_name)
        continue
    print(f"  [BUILD] {src_onnx.name} -> {eng_name} ...")
    _build_engine_trt11(src_onnx, eng_path)

if missing_sources:
    raise RuntimeError(
        f"Could not find matching .onnx files in {onnx_dir} for: {missing_sources}\n"
        f"Available ONNX files: {[p.name for p in onnx_files]}"
    )

print("[PASS] All TensorRT 11 engines built cleanly with native 5D GridSample.")
PYEOF

# Restore python user ownership if run as root
if id python >/dev/null 2>&1; then
    $SUDO chown -R python:python "${VENV_DIR}" "${DITTO_ROOT}"
fi

echo ""
echo "=== [9/9] Full Unified Stack Verification & Online TensorRT 11 Benchmark ==="
"${VENV_PY}" - "${DITTO_ROOT}" "${TRT_OUT_DIR}" "${ONLINE_CFG}" "${TEST_IMG}" "${RUN_BENCH}" <<'PYEOF'
import os, sys, time
import numpy as np
import torch
import transformers
import TTS
import llama_cpp
from llama_cpp import Llama
import Pyro5.api
import tensorrt as trt
import onnxruntime as ort
import stream_pipeline_online as spo
import stream_pipeline_offline

ditto_root, trt_dir, cfg_pkl, img_path, run_bench = sys.argv[1:6]

print("---------------------------------------------------------------------")
print(f"PyTorch          : {torch.__version__} | CUDA={torch.cuda.is_available()}")
if torch.cuda.is_available():
    print(f"GPU              : {torch.cuda.get_device_name(0)} | Cap={torch.cuda.get_device_capability(0)}")
    x = torch.randn(1024, 1024, device="cuda", dtype=torch.bfloat16)
    print(f"BF16 Matmul      : OK ({(x @ x).mean().item():.5f})")
print(f"llama-cpp-python : {llama_cpp.__version__} | GPU Offload={llama_cpp.llama_supports_gpu_offload()}")
print(f"Transformers     : {transformers.__version__} (must be < 5.0.0)")
print(f"Coqui TTS        : {getattr(TTS, '__version__', 'OK')}")
print(f"TensorRT         : {trt.__version__}")
print(f"ORT Providers    : {ort.get_available_providers()}")
print(f"Ditto Online SDK : {spo.__file__}")
print("---------------------------------------------------------------------")

assert int(transformers.__version__.split(".")[0]) < 5, "transformers >= 5.0.0 detected!"
assert llama_cpp.llama_supports_gpu_offload(), "llama-cpp-python built without CUDA GPU offload!"

if int(run_bench) == 1 and img_path and os.path.isfile(img_path):
    frames = []
    class CounterWriter:
        def __call__(self, frame_rgb, fmt="rgb"):
            frames.append(frame_rgb.shape)
        def close(self):
            pass

    spo.VideoWriterByImageIO = lambda *a, **kw: CounterWriter()
    sdk = spo.StreamSDK(cfg_pkl, trt_dir)
    sdk.setup(img_path, "/tmp/unused.mp4", online_mode=True, sampling_timesteps=10, overlap_v2=10, fade_type="")

    speech_16k = np.zeros(16000, dtype=np.float32)
    chunksize = (3, 5, 2)
    buf = np.concatenate([np.zeros(chunksize[0] * 640, dtype=np.float32), speech_16k])
    step_len = chunksize[1] * 640
    split_len = sum(chunksize) * 640 + 80

    t0 = time.perf_counter()
    fed = 0
    while fed < len(speech_16k):
        if len(buf) < split_len:
            buf = np.concatenate([buf, np.zeros(split_len - len(buf), dtype=np.float32)])
        sdk.run_chunk(np.ascontiguousarray(buf[:split_len], dtype=np.float32), chunksize=chunksize)
        buf = buf[step_len:]
        fed += step_len
    sdk.close()
    elapsed = time.perf_counter() - t0
    fps = len(frames) / max(elapsed, 1e-6)
    print(f"[BENCHMARK] Rendered {len(frames)} frames in {elapsed:.2f}s -> {fps:.1f} FPS (real-time target: 25.0 FPS)")
PYEOF

echo ""
echo "====================================================================="
echo "ONE-SHOT SETUP COMPLETE"
echo "  Venv          : ${VENV_DIR}"
echo "  Ditto Engines : ${TRT_OUT_DIR}"
echo "  Shared Libs   : Add this to LD_LIBRARY_PATH in your /etc env if needed:"
echo "                  ${EXTRA_LIBS}"
echo "====================================================================="
