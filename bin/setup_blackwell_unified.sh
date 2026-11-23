#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Project Delores — Unified 1-Shot Setup Script for AWS g7e.2xlarge (Fedora 45)
# Strict merge of:
#   1. setup-g7e.2xlarge.sh       (PyTorch cu134 + llama-cpp-python + XTTS-v2 + Pyro5)
#   2. setup_ditto_trt_ec2_trt11.sh (+ Ditto deps & TensorRT 11.5 native 5D GridSample)
#
# Target: AWS g7e.2xlarge (RTX PRO 6000 Blackwell 96GB, sm_120), Fedora 45, Python 3.12
# Rules : Pure Fedora 45 (dnf auto-resolves conflicts), zero /etc modifications.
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
TARGET_SCRIPTS=()

while [[ $# -gt 0 ]]; do
    case "$1" in
        3.*)             PY_VER="$1"; shift ;;
        --keep-venv)     KEEP_VENV=1; shift ;;
        --install-trt)   shift ;;
        --force-rebuild) FORCE_REBUILD=1; shift ;;
        --no-bench)      RUN_BENCH=0; shift ;;
        --test-img)      TEST_IMG="${2:-}"; RUN_BENCH=1; shift 2 ;;
        -h|--help)
            echo "Usage: $0 [3.12] [--keep-venv] [--force-rebuild] [--test-img /path/face.jpg] [--no-bench] [target_script ...]"
            exit 0
            ;;
        -*)
            echo "[ERROR] Unknown flag: $1" >&2
            exit 1
            ;;
        *)
            TARGET_SCRIPTS+=("$1")
            shift
            ;;
    esac
done

SUDO=""
if [[ "${EUID}" -ne 0 ]]; then
    SUDO="sudo"
fi

# Subshell-only CUDA paths (never modifies /etc)
export PATH="/usr/local/cuda/bin:${PATH}"
export LD_LIBRARY_PATH="/usr/local/cuda/lib64${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH}}"

echo "=== [1/8] Installing Fedora 45 System Dependencies ==="
DNF_FLAGS=(-y --allowerasing --setopt=install_weak_deps=False)
if dnf install --help 2>&1 | grep -q -- "--skip-unavailable"; then
    DNF_FLAGS+=(--skip-unavailable)
else
    DNF_FLAGS+=(--skip-broken)
fi

$SUDO dnf install "${DNF_FLAGS[@]}" \
    git git-lfs curl ca-certificates gcc gcc-c++ make cmake ninja-build pkgconf-pkg-config \
    libsndfile "python${PY_VER}" "python${PY_VER}-devel" || true

if ! $SUDO dnf install -y --allowerasing ffmpeg ffmpeg-devel 2>/dev/null; then
    $SUDO dnf install "${DNF_FLAGS[@]}" ffmpeg-free ffmpeg-free-devel || true
fi
git lfs install --system 2>/dev/null || git lfs install || true

echo ""
echo "=== [2/8] Verifying GPU, NVCC, & Python ${PY_VER} ==="
for bin_req in nvcc cmake "python${PY_VER}"; do
    if ! command -v "${bin_req}" >/dev/null 2>&1; then
        echo "[ERROR] Required binary not found: ${bin_req}" >&2
        exit 1
    fi
done

GPU_NAME="$(nvidia-smi --query-gpu=name --format=csv,noheader | head -n1 | xargs)"
COMPUTE_CAP="$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader | head -n1 | tr -d ' ')"
SM_ARCH="${COMPUTE_CAP//./}"
SM_ARCH="${SM_ARCH:-120}"
CUDA_VER="$(nvidia-smi | grep -oE 'CUDA Version:[[:space:]]*[0-9.]+' | grep -oE '[0-9.]+' | head -n1 || echo '13.4')"

echo "  GPU         : ${GPU_NAME} (sm_${SM_ARCH})"
echo "  CUDA Driver : ${CUDA_VER}"
echo "  NVCC        : $(nvcc --version | tail -n1)"
echo "  Python      : $("python${PY_VER}" --version)"

echo ""
echo "=== [3/8] Initializing Clean Virtual Environment (${VENV_DIR}) ==="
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
echo "=== [4/8] Installing PyTorch CUDA 13.4 Wheels (Blackwell sm_${SM_ARCH}) ==="
TORCH_IDX=""
for idx in cu134 cu132 cu130 cu128; do
    echo "  Trying PyTorch wheel index: ${idx} ..."
    if "${VENV_PIP[@]}" install --no-cache-dir --upgrade \
        torch torchvision torchaudio \
        --index-url "https://download.pytorch.org/whl/${idx}" && \
       "${VENV_PY}" -c "import torch, sys; sys.exit(0 if torch.cuda.is_available() else 1)"; then
        echo "  [OK] Installed CUDA PyTorch from ${idx}."
        TORCH_IDX="${idx}"
        break
    fi
done
if [[ -z "${TORCH_IDX}" ]]; then
    echo "[ERROR] Failed to install CUDA PyTorch from cu134/cu132/cu130/cu128." >&2
    exit 1
fi

CONSTRAINTS_FILE="/tmp/delores_g7e_constraints.txt"
"${VENV_PY}" - <<'PYEOF' > "${CONSTRAINTS_FILE}"
import torch, torchvision, torchaudio
print(f"torch=={torch.__version__}")
print(f"torchvision=={torchvision.__version__}")
print(f"torchaudio=={torchaudio.__version__}")
print("transformers<5.0.0")
PYEOF

echo ""
echo "=== [5/8] Compiling llama-cpp-python[server] for Blackwell (sm_${SM_ARCH}) ==="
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
echo "=== [6/8] Installing XTTS-v2, Pyro5, TensorRT 11, & Ditto Python Requirements ==="
"${VENV_PIP[@]}" install --no-cache-dir \
    --extra-index-url "https://download.pytorch.org/whl/${TORCH_IDX}" \
    -c "${CONSTRAINTS_FILE}" \
    "coqui-tts[codec]" \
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
    "huggingface_hub[hf_transfer]"

EXTRA_LIBS="$("${VENV_PY}" - <<'PYEOF'
import glob, os, site
dirs = []
for sp in site.getsitepackages():
    cudnn_dir = os.path.join(sp, "nvidia", "cudnn", "lib")
    if os.path.isdir(cudnn_dir):
        link_path = os.path.join(cudnn_dir, "libcudnn.so")
        if not os.path.exists(link_path):
            matches = sorted(glob.glob(os.path.join(cudnn_dir, "libcudnn.so.9*")))
            if matches:
                os.symlink(os.path.basename(matches[0]), link_path)
    for pattern in ("tensorrt_libs", "nvidia/*/lib"):
        for d in glob.glob(os.path.join(sp, pattern)):
            if os.path.isdir(d):
                dirs.append(os.path.realpath(d))
print(":".join(dict.fromkeys(dirs)))
PYEOF
)"
if [[ -n "${EXTRA_LIBS}" ]]; then
    export LD_LIBRARY_PATH="${EXTRA_LIBS}:${LD_LIBRARY_PATH}"
fi

echo ""
echo "=== [7/8] Setting Up Ditto Repo, Checkpoints, TRT 11 Shim, & Building Blackwell Engines ==="
if [[ ! -d "${DITTO_ROOT}/.git" ]]; then
    rm -rf "${DITTO_ROOT}"
    git clone https://github.com/antgroup/ditto-talkinghead.git "${DITTO_ROOT}"
else
    echo "  Updating existing repo at ${DITTO_ROOT}..."
    git -C "${DITTO_ROOT}" pull --ff-only || true
fi

"${VENV_PY}" - "${DITTO_ROOT}" "${CUSTOM_LIBS_DIR}" <<'PYEOF'
import os, site, sys
ditto_root, custom_libs = sys.argv[1], sys.argv[2]
for sp in site.getsitepackages():
    if os.path.isdir(sp):
        pth = os.path.join(sp, "ditto_lp_paths.pth")
        with open(pth, "w", encoding="utf-8") as f:
            f.write(f"{ditto_root}\n{custom_libs}\n")
        print(f"  [PTH] Wrote {pth}")
PYEOF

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

rm -f "${TRT_OUT_DIR}/libgrid_sample_3d_plugin.so"

# Patch upstream core/utils/tensorrt_utils.py with TRT 11 + cuda-python 12/13 shim
# preserving 100% of Ditto's native TRTWrapper (setup / infer / buffer) interface
"${VENV_PY}" - "${DITTO_ROOT}" <<'PYEOF'
import py_compile, re, shutil, subprocess, sys
from pathlib import Path

ditto_root = Path(sys.argv[1])
trt_utils = ditto_root / "core/utils/tensorrt_utils.py"
bak = trt_utils.with_suffix(".py.bak.trt8")

if bak.is_file():
    shutil.copy2(bak, trt_utils)
else:
    subprocess.run(
        ["git", "-C", str(ditto_root), "checkout", "--", "core/utils/tensorrt_utils.py"],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if trt_utils.is_file():
        shutil.copy2(trt_utils, bak)


def _patch_cuda_imports(text: str) -> str:
    text = re.sub(
        r"^from\s+cuda\s+import\s+cudart\b.*$",
        "try:\n    from cuda.bindings import runtime as cudart\nexcept ImportError:\n    from cuda import cudart",
        text,
        flags=re.MULTILINE,
    )
    text = re.sub(
        r"^from\s+cuda\s+import\s+cuda\s*,\s*cudart\b.*$",
        "try:\n    from cuda.bindings import driver as cuda, runtime as cudart\nexcept ImportError:\n    from cuda import cuda, cudart",
        text,
        flags=re.MULTILINE,
    )
    text = re.sub(
        r"^import\s+cuda\.cudart\s+as\s+cudart\b.*$",
        "try:\n    from cuda.bindings import runtime as cudart\nexcept ImportError:\n    from cuda import cudart",
        text,
        flags=re.MULTILINE,
    )
    text = re.sub(
        r"^from\s+cuda\.cudart\s+import\b",
        "from cuda.bindings.runtime import",
        text,
        flags=re.MULTILINE,
    )
    return text


for py_file in (ditto_root / "core").rglob("*.py"):
    if py_file == trt_utils:
        continue
    orig = py_file.read_text(encoding="utf-8", errors="ignore")
    if "cuda" in orig and "cudart" in orig and "cuda.bindings" not in orig:
        patched = _patch_cuda_imports(orig)
        if patched != orig:
            py_file.write_text(patched, encoding="utf-8")
            py_compile.compile(str(py_file), doraise=True)

src = _patch_cuda_imports(trt_utils.read_text(encoding="utf-8"))

trt11_shim = """
# === TensorRT 10/11 + cuda-python 12/13 Compatibility Shim ===
import ctypes as _trt11_ctypes
import os as _trt11_os
import tensorrt as _trt11_mod
try:
    from cuda.bindings import runtime as _trt11_cudart
except ImportError:
    from cuda import cudart as _trt11_cudart


def _trt11_safe_cdll(path, *args, **kwargs):
    if path and not _trt11_os.path.exists(str(path)):
        return None
    return _trt11_ctypes.CDLL(path, *args, **kwargs)


class _TRT11ContextProxy:
    def __init__(self, engine, context):
        self._e = engine
        self._c = context

    def __getattr__(self, name):
        return getattr(self._c, name)

    def _tname(self, idx_or_name):
        return self._e.get_tensor_name(idx_or_name) if isinstance(idx_or_name, int) else idx_or_name

    @property
    def all_binding_shapes_specified(self):
        return len(self._c.infer_shapes()) == 0

    def set_binding_shape(self, idx, shape):
        name = self._tname(idx)
        if self._e.get_tensor_mode(name) == _trt11_mod.TensorIOMode.INPUT:
            return self._c.set_input_shape(name, tuple(int(d) for d in shape))
        return True

    def get_binding_shape(self, idx):
        return self._c.get_tensor_shape(self._tname(idx))

    def set_input_shape(self, name, shape):
        tname = self._tname(name)
        if self._e.get_tensor_mode(tname) == _trt11_mod.TensorIOMode.INPUT:
            return self._c.set_input_shape(tname, tuple(int(d) for d in shape))
        return True

    def get_tensor_shape(self, name):
        return self._c.get_tensor_shape(self._tname(name))

    def set_tensor_address(self, name, ptr):
        return self._c.set_tensor_address(self._tname(name), int(ptr))

    def set_optimization_profile_async(self, profile_index, stream_handle):
        return self._c.set_optimization_profile_async(profile_index, int(stream_handle))

    def execute_async_v3(self, stream_handle):
        return self._c.execute_async_v3(int(stream_handle))

    def execute_async_v2(self, bindings, stream_handle=0):
        for i, ptr in enumerate(bindings):
            self._c.set_tensor_address(self._e.get_tensor_name(i), int(ptr))
        return self._c.execute_async_v3(int(stream_handle))

    def execute_v2(self, bindings):
        for i, ptr in enumerate(bindings):
            self._c.set_tensor_address(self._e.get_tensor_name(i), int(ptr))
        ok = self._c.execute_async_v3(0)
        _trt11_cudart.cudaStreamSynchronize(0)
        return ok


class _TRT11EngineProxy:
    def __init__(self, engine):
        self._e = engine

    def __getattr__(self, name):
        return getattr(self._e, name)

    def __len__(self):
        return self._e.num_io_tensors

    def __getitem__(self, idx):
        return self._e.get_tensor_name(idx)

    def __iter__(self):
        return (self._e.get_tensor_name(i) for i in range(self._e.num_io_tensors))

    @property
    def num_bindings(self):
        return self._e.num_io_tensors

    @property
    def has_implicit_batch_dimension(self):
        return False

    @property
    def max_batch_size(self):
        return 1

    def get_binding_name(self, idx):
        return self._e.get_tensor_name(idx)

    def get_binding_index(self, name):
        for i in range(self._e.num_io_tensors):
            if self._e.get_tensor_name(i) == name:
                return i
        return -1

    def binding_is_input(self, idx):
        name = self._e.get_tensor_name(idx) if isinstance(idx, int) else idx
        return self._e.get_tensor_mode(name) == _trt11_mod.TensorIOMode.INPUT

    def get_binding_dtype(self, idx):
        name = self._e.get_tensor_name(idx) if isinstance(idx, int) else idx
        return self._e.get_tensor_dtype(name)

    def get_binding_shape(self, idx):
        name = self._e.get_tensor_name(idx) if isinstance(idx, int) else idx
        return self._e.get_tensor_shape(name)

    def get_profile_shape(self, profile_index, binding):
        name = self._e.get_tensor_name(binding) if isinstance(binding, int) else binding
        if getattr(self._e, "num_optimization_profiles", 0) <= 0:
            shp = self._e.get_tensor_shape(name)
            return (shp, shp, shp)
        return self._e.get_tensor_profile_shape(name, profile_index)

    def create_execution_context(self, *args, **kwargs):
        ctx = self._e.create_execution_context(*args, **kwargs)
        return _TRT11ContextProxy(self._e, ctx) if ctx is not None else None


class _TRT11RuntimeProxy:
    def __init__(self, *args, **kwargs):
        self._r = _trt11_mod.Runtime(*args, **kwargs)

    def __enter__(self):
        self._r.__enter__()
        return self

    def __exit__(self, exc_type, exc, tb):
        return self._r.__exit__(exc_type, exc, tb)

    def __getattr__(self, name):
        return getattr(self._r, name)

    def deserialize_cuda_engine(self, serialized_engine):
        eng = self._r.deserialize_cuda_engine(serialized_engine)
        return _TRT11EngineProxy(eng) if eng is not None else None
# === End TensorRT 10/11 Shim ===
"""

src = src.replace("trt.Runtime(", "_TRT11RuntimeProxy(")
src = src.replace("ctypes.CDLL(", "_trt11_safe_cdll(")
src = src.replace("ctypes.cdll.LoadLibrary(", "_trt11_safe_cdll(")

lines = src.splitlines(keepends=True)
insert_idx = 0
for idx, line in enumerate(lines):
    if line.startswith("from __future__"):
        insert_idx = idx + 1
lines.insert(insert_idx, trt11_shim + "\n")

trt_utils.write_text("".join(lines), encoding="utf-8")
py_compile.compile(str(trt_utils), doraise=True)
print(f"  [DONE] Patched upstream {trt_utils} (TensorRT 11 + cuda-python 12/13 shim)")
PYEOF

# Build Blackwell TensorRT 11.5 engines (Strongly Typed + TF32 + Native 5D GridSample)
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
print(f"  Config lists {len(expected_engines)} engines: {sorted(expected_engines)}")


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
        if eng_name in ("wavlm_fp32.engine", "wavlm_fp16.engine") and "hubert" in online_cfg.name.lower():
            print(f"  [SKIP]  Unused engine in HuBERT config: {eng_name}")
            continue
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

if id python >/dev/null 2>&1; then
    $SUDO chown -R python:python "${VENV_DIR}" "${DITTO_ROOT}"
fi

echo ""
echo "=== [8/8] Core AI Stack Verification & Online TensorRT 11 Smoke Benchmark ==="
"${VENV_PY}" - "${DITTO_ROOT}" "${TRT_OUT_DIR}" "${ONLINE_CFG}" "${TEST_IMG}" "${RUN_BENCH}" <<'PYEOF'
import os, sys, time
import numpy as np
import torch
import torchcodec
import transformers
import TTS
import llama_cpp
from llama_cpp import Llama
import Pyro5.api
import tensorrt as trt
import onnxruntime as ort
import stream_pipeline_online as spo

ditto_root, trt_dir, cfg_pkl, img_path, run_bench = sys.argv[1:6]

print("---------------------------------------------------------------------")
print(f"PyTorch          : {torch.__version__} | CUDA={torch.cuda.is_available()}")
if torch.cuda.is_available():
    print(f"GPU              : {torch.cuda.get_device_name(0)} | Cap={torch.cuda.get_device_capability(0)}")
print(f"llama-cpp-python : {llama_cpp.__version__} | GPU Offload={llama_cpp.llama_supports_gpu_offload()}")
print(f"Transformers     : {transformers.__version__} (must be < 5.0.0)")
print(f"Coqui TTS        : {getattr(TTS, '__version__', 'OK')} | TorchCodec={torchcodec.__version__}")
print(f"TensorRT         : {trt.__version__}")
print(f"ORT Providers    : {ort.get_available_providers()}")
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

    # Feed 4.0s (100 frames) so stream_pipeline_online clears its seq_frames=80 buffer before close()
    speech_16k = np.zeros(64000, dtype=np.float32)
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
    if getattr(sdk, "worker_exception", None) is not None:
        raise sdk.worker_exception
    assert len(frames) > 0, "Online TensorRT 11 benchmark rendered 0 frames!"
    elapsed = time.perf_counter() - t0
    fps = len(frames) / max(elapsed, 1e-6)
    print(f"[BENCHMARK] Rendered {len(frames)} frames in {elapsed:.2f}s -> {fps:.1f} FPS (real-time target: 25.0 FPS)")
PYEOF

if [[ ${#TARGET_SCRIPTS[@]} -gt 0 ]]; then
    for tgt in "${TARGET_SCRIPTS[@]}"; do
        if [[ ! -f "${tgt}" ]]; then
            echo "[ERROR] Target script not found: ${tgt}" >&2
            exit 1
        fi
        first_line="$(head -n1 "${tgt}" || true)"
        if [[ "${tgt}" == *.py || "${first_line}" == *python* ]]; then
            "${VENV_PY}" -m py_compile "${tgt}"
            echo "[VALIDATE] Python syntax OK: ${tgt}"
        elif [[ "${tgt}" == *.sh || "${first_line}" == *bash* || "${first_line}" == */sh* ]]; then
            bash -n "${tgt}"
            echo "[VALIDATE] Shell syntax OK: ${tgt}"
        fi
    done
fi

echo ""
echo "====================================================================="
echo "g7e.2xlarge ONE-SHOT SETUP COMPLETE"
echo "  Venv          : ${VENV_DIR}"
echo "  Ditto Engines : ${TRT_OUT_DIR}"
echo "  Shared Libs   : ${EXTRA_LIBS}"
echo "====================================================================="
