#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Project Delores — Option 2: Build Ditto TensorRT Online Engines on EC2 (Blackwell)
# Grounded in /python/ditto-talkinghead layout on g7e.2xlarge:
#   - Already present: stream_pipeline_online.py, scripts/cvt_onnx_to_trt.py,
#     core/utils/tensorrt_utils.py, checkpoints/ditto_cfg/v0.4_hubert_cfg_trt_online.pkl
#   - Downloads missing checkpoints/ditto_onnx/* from digital-avatar/ditto-talkinghead
#   - Builds Blackwell-native engines into checkpoints/ditto_trt_custom
#   - Verifies every engine referenced in v0.4_hubert_cfg_trt_online.pkl
#
# Usage:
#   ./setup_ditto_trt_ec2.sh [--install-trt] [--build-plugin] [--force-rebuild] [--test-img /path/to/face.png]
# ==============================================================================

DITTO_ROOT="${DITTO_ROOT:-/python/ditto-talkinghead}"
VENV_PY="${VENV_PY:-/python/.venv/bin/python}"
TRT_OUT_DIR="${TRT_OUT_DIR:-${DITTO_ROOT}/checkpoints/ditto_trt_custom}"
ONNX_DIR="${DITTO_ROOT}/checkpoints/ditto_onnx"
ONLINE_CFG="${DITTO_ROOT}/checkpoints/ditto_cfg/v0.4_hubert_cfg_trt_online.pkl"

INSTALL_TRT=0
BUILD_PLUGIN=0
FORCE_REBUILD=0
TEST_IMG="${DITTO_ROOT}/example/image.png"
RUN_BENCH=1

while [[ $# -gt 0 ]]; do
    case "$1" in
        --install-trt)   INSTALL_TRT=1; shift ;;
        --build-plugin)  BUILD_PLUGIN=1; shift ;;
        --force-rebuild) FORCE_REBUILD=1; shift ;;
        --no-bench)      RUN_BENCH=0; shift ;;
        --test-img)      TEST_IMG="${2:-}"; RUN_BENCH=1; shift 2 ;;
        -h|--help)
            echo "Usage: $0 [--install-trt] [--build-plugin] [--force-rebuild] [--test-img /path/to/face.png] [--no-bench]"
            exit 0
            ;;
        *)
            echo "[ERROR] Unknown argument: $1" >&2
            exit 1
            ;;
    esac
done

if [[ ! -x "$VENV_PY" ]]; then
    echo "[ERROR] Python venv executable not found: $VENV_PY" >&2
    exit 1
fi
if [[ ! -d "$DITTO_ROOT" ]]; then
    echo "[ERROR] Ditto repo not found: $DITTO_ROOT" >&2
    exit 1
fi

echo "=== 1. Hardware & CUDA Probe ==="
GPU_NAME="$(nvidia-smi --query-gpu=name --format=csv,noheader | head -n1)"
COMPUTE_CAP="$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader | head -n1)"
CUDA_VER="$(nvidia-smi | sed -n 's/.*CUDA Version: \([0-9.]*\).*/\1/p' | head -n1)"
CUDA_MAJOR="${CUDA_VER%%.*}"
SM_ARCH="${COMPUTE_CAP//./}"
echo "  GPU         : ${GPU_NAME} (compute_cap=${COMPUTE_CAP}, sm_${SM_ARCH})"
echo "  CUDA Driver : ${CUDA_VER} (major=${CUDA_MAJOR})"
echo "  DITTO_ROOT  : ${DITTO_ROOT}"
echo "  ONLINE_CFG  : ${ONLINE_CFG}"
echo "  TRT_OUT_DIR : ${TRT_OUT_DIR}"

echo ""
echo "=== 2. TensorRT, cuda-python & polygraphy Check ==="
TRT_VER="$("$VENV_PY" -c 'import tensorrt as trt; print(trt.__version__)' 2>/dev/null || true)"
if [[ -z "$TRT_VER" || "$INSTALL_TRT" -eq 1 ]]; then
    echo "[INFO] Installing TensorRT for CUDA ${CUDA_MAJOR} + cuda-python + polygraphy (pinning torch)..."
    TORCH_VER="$("$VENV_PY" -c 'import torch; print(torch.__version__)' 2>/dev/null || true)"
    CONSTRAINTS_ARG=()
    if [[ -n "$TORCH_VER" ]]; then
        echo "torch==${TORCH_VER}" > /tmp/ditto_torch_constraint.txt
        CONSTRAINTS_ARG=(-c /tmp/ditto_torch_constraint.txt)
        echo "  Pinned torch==${TORCH_VER}"
    fi
    if [[ "${CUDA_MAJOR:-13}" -ge 13 ]]; then
        "$VENV_PY" -m pip install --upgrade tensorrt-cu13 cuda-python polygraphy "${CONSTRAINTS_ARG[@]}"
    else
        "$VENV_PY" -m pip install --upgrade tensorrt-cu12 cuda-python polygraphy "${CONSTRAINTS_ARG[@]}"
    fi
    TRT_VER="$("$VENV_PY" -c 'import tensorrt as trt; print(trt.__version__)')"
fi
echo "  TensorRT    : ${TRT_VER}"
TRT_MAJOR="${TRT_VER%%.*}"

# Export pip-installed TensorRT shared library dir so plugins & runtime find libnvinfer.so
TRT_LIB_DIR="$("$VENV_PY" -c 'import os, tensorrt_libs; print(os.path.dirname(tensorrt_libs.__file__))' 2>/dev/null || true)"
if [[ -n "$TRT_LIB_DIR" ]]; then
    export LD_LIBRARY_PATH="${TRT_LIB_DIR}:${LD_LIBRARY_PATH:-}"
    echo "  TRT Lib Dir : ${TRT_LIB_DIR}"
fi

echo ""
echo "=== 3. Download Missing ditto_onnx/* Checkpoints ==="
if [[ ! -d "$ONNX_DIR" || -z "$(ls -A "$ONNX_DIR"/*.onnx 2>/dev/null || true)" ]]; then
    echo "[INFO] checkpoints/ditto_onnx is missing — pulling ditto_onnx/* from digital-avatar/ditto-talkinghead..."
    "$VENV_PY" - "$DITTO_ROOT" <<'PYEOF'
import sys
from pathlib import Path
from huggingface_hub import snapshot_download

ditto_root = Path(sys.argv[1])
ckpt_dir = ditto_root / "checkpoints"
ckpt_dir.mkdir(parents=True, exist_ok=True)
snapshot_download(
    repo_id="digital-avatar/ditto-talkinghead",
    local_dir=str(ckpt_dir),
    allow_patterns=[
        "ditto_onnx/*",
        "ditto_cfg/v0.4_hubert_cfg_trt_online.pkl",
    ],
)
print("[DONE] Downloaded checkpoints/ditto_onnx/*")
PYEOF
else
    echo "  [OK] Found existing ONNX models in ${ONNX_DIR}"
fi

mkdir -p "$TRT_OUT_DIR"

echo ""
echo "=== 4. Check / Build libgrid_sample_3d_plugin.so (for warp_network) ==="
PLUGIN_SO="${TRT_OUT_DIR}/libgrid_sample_3d_plugin.so"
if [[ ! -f "$PLUGIN_SO" && -f "${ONNX_DIR}/libgrid_sample_3d_plugin.so" ]]; then
    cp -f "${ONNX_DIR}/libgrid_sample_3d_plugin.so" "$PLUGIN_SO"
fi

PLUGIN_OK=0
if [[ -f "$PLUGIN_SO" && "$BUILD_PLUGIN" -eq 0 ]]; then
    if "$VENV_PY" - "$PLUGIN_SO" <<'PYEOF' 2>/dev/null
import ctypes, sys, tensorrt as trt
ctypes.CDLL(sys.argv[1], mode=ctypes.RTLD_GLOBAL)
trt.init_libnvinfer_plugins(trt.Logger(trt.Logger.WARNING), "")
reg = trt.get_plugin_registry()
names = [c.name for c in reg.plugin_creator_list]
assert any("grid_sample" in n.lower() or "gridsample" in n.lower() for n in names), f"Not registered: {names}"
PYEOF
    then
        PLUGIN_OK=1
        echo "  [OK] libgrid_sample_3d_plugin.so loads cleanly with TensorRT ${TRT_VER}."
    else
        echo "  [WARN] Bundled libgrid_sample_3d_plugin.so is ABI-incompatible with TensorRT ${TRT_VER} / CUDA ${CUDA_VER}."
    fi
fi

if [[ "$PLUGIN_OK" -eq 0 ]]; then
    echo "[INFO] Compiling native sm_${SM_ARCH} libgrid_sample_3d_plugin.so..."
    NVINFER_H="$(find /usr/include /usr/local/include /usr/local/TensorRT* -name 'NvInfer.h' 2>/dev/null | head -n1 || true)"
    if [[ -z "$NVINFER_H" ]]; then
        echo ""
        echo "[ACTION REQUIRED] TensorRT C++ headers (NvInfer.h) were not found on this EC2."
        echo "  Install the Ubuntu TensorRT dev headers, then re-run with --build-plugin:"
        echo ""
        echo "    sudo apt-get update && sudo apt-get install -y cmake build-essential libnvinfer-dev libnvinfer-plugin-dev"
        echo "    $0 --build-plugin"
        echo ""
        exit 2
    fi

    TRT_INC_DIR="$(dirname "$NVINFER_H")"
    BUILD_DIR="/tmp/grid-sample3d-trt-plugin"
    rm -rf "$BUILD_DIR"
    git clone --depth 1 https://github.com/SeanWangJS/grid-sample3d-trt-plugin.git "$BUILD_DIR"
    mkdir -p "${BUILD_DIR}/build"
    pushd "${BUILD_DIR}/build" >/dev/null
    cmake .. \
        -DCMAKE_CUDA_ARCHITECTURES="${SM_ARCH}" \
        -DTENSORRT_INCLUDE_DIR="${TRT_INC_DIR}" \
        -DTENSORRT_LIBRARY_DIR="${TRT_LIB_DIR:-/usr/lib/x86_64-linux-gnu}"
    make -j"$(nproc)"
    BUILT_SO="$(find . -name 'libgrid_sample_3d_plugin.so' | head -n1)"
    if [[ -z "$BUILT_SO" ]]; then
        echo "[ERROR] Build completed without producing libgrid_sample_3d_plugin.so" >&2
        exit 1
    fi
    cp -f "$BUILT_SO" "$PLUGIN_SO"
    cp -f "$BUILT_SO" "${ONNX_DIR}/libgrid_sample_3d_plugin.so"
    popd >/dev/null
    echo "  [DONE] Built native sm_${SM_ARCH} plugin -> ${PLUGIN_SO}"
fi

echo ""
echo "=== 5. Upgrade core/utils/tensorrt_utils.py for TensorRT 10+/11+ ==="
"$VENV_PY" - "$DITTO_ROOT" "$TRT_MAJOR" <<'PYEOF'
import py_compile, shutil, sys
from pathlib import Path

ditto_root = Path(sys.argv[1])
trt_major = int(sys.argv[2])
trt_utils = ditto_root / "core/utils/tensorrt_utils.py"

if trt_major < 10:
    print(f"  [OK] TensorRT {trt_major}.x matches Ditto native TRT 8 API.")
    sys.exit(0)

src = trt_utils.read_text(encoding="utf-8")
if "execute_async_v3" in src:
    print("  [OK] core/utils/tensorrt_utils.py already upgraded for TensorRT 10+.")
    sys.exit(0)

bak = trt_utils.with_suffix(".py.bak.trt8")
if not bak.exists():
    shutil.copy2(trt_utils, bak)

trt10_wrapper = r'''import ctypes
import os
import numpy as np
import tensorrt as trt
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

        # Auto-load GridSample3D plugin if alongside engine or explicitly provided
        candidates = [
            plugin_path,
            os.path.join(os.path.dirname(engine_path), "libgrid_sample_3d_plugin.so"),
        ]
        for p in candidates:
            if p and os.path.isfile(p):
                ctypes.CDLL(p, mode=ctypes.RTLD_GLOBAL)
                break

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
trt_utils.write_text(trt10_wrapper, encoding="utf-8")
py_compile.compile(str(trt_utils), doraise=True)
print(f"  [DONE] Upgraded {trt_utils} for TensorRT {trt_major}+ (backup: {bak.name})")
PYEOF

echo ""
echo "=== 6. Convert ditto_onnx -> Blackwell TensorRT Engines ==="
if [[ "$FORCE_REBUILD" -eq 1 ]]; then
    rm -f "${TRT_OUT_DIR}"/*.engine
fi

pushd "$DITTO_ROOT" >/dev/null
"$VENV_PY" scripts/cvt_onnx_to_trt.py \
    --onnx_dir "${ONNX_DIR}" \
    --trt_dir "${TRT_OUT_DIR}"
popd >/dev/null

echo ""
echo "=== 7. Verify All Engines Referenced by v0.4_hubert_cfg_trt_online.pkl ==="
"$VENV_PY" - "$ONLINE_CFG" "$TRT_OUT_DIR" <<'PYEOF'
import os, pickle, sys

cfg_pkl, trt_dir = sys.argv[1], sys.argv[2]
with open(cfg_pkl, "rb") as f:
    cfg = pickle.load(f)

expected = set()
def walk(obj):
    if isinstance(obj, dict):
        for v in obj.values():
            walk(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            walk(v)
    elif isinstance(obj, str) and obj.endswith(".engine"):
        expected.add(os.path.basename(obj))

walk(cfg)
existing = {f for f in os.listdir(trt_dir) if f.endswith(".engine")}
missing = sorted(expected - existing)

print(f"  Expected by config : {len(expected)} engines")
print(f"  Present in TRT dir : {len(existing)} engines")
for name in sorted(existing):
    sz_mb = os.path.getsize(os.path.join(trt_dir, name)) / (1024 * 1024)
    print(f"    [OK] {name} ({sz_mb:.1f} MB)")
if missing:
    print(f"  [ERROR] Missing engines required by online config: {missing}", file=sys.stderr)
    sys.exit(1)
print("  [PASS] All engines required by v0.4_hubert_cfg_trt_online.pkl are present.")
PYEOF

if [[ "$RUN_BENCH" -eq 1 && -n "$TEST_IMG" && -f "$TEST_IMG" ]]; then
    echo ""
    echo "=== 8. Online TRT Smoke Benchmark (10 steps, 1.0s synthetic audio) ==="
    "$VENV_PY" - "$DITTO_ROOT" "$TRT_OUT_DIR" "$ONLINE_CFG" "$TEST_IMG" "$PLUGIN_SO" <<'PYEOF'
import ctypes, os, sys, time
import numpy as np

ditto_root, trt_dir, cfg_pkl, img_path, plugin_so = sys.argv[1:6]
sys.path.insert(0, ditto_root)
if os.path.isfile(plugin_so):
    ctypes.CDLL(plugin_so, mode=ctypes.RTLD_GLOBAL)

import stream_pipeline_online as spo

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
fi

echo ""
echo "=== Option 2 EC2 TensorRT Setup Complete ==="
echo "Next: sync your patched /python/custom_libs/LP_voice2face.py to EC2 and restart run_g7_gemma.py."
