#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Project Delores — Option 2 (TensorRT 11.2+ / Blackwell Native 5D GridSample)
# Runs ON THE EC2 INSTANCE (g7e.2xlarge / RTX PRO 6000 Blackwell / CUDA 13.4)
#
# Key TensorRT 11.5 upgrades:
#   - ZERO C++ plugins / ZERO libnvinfer-dev needed (uses TRT 11.2+ native 5D GridSample)
#   - ZERO deprecated --fp16 / BuilderFlag.FP16 flags (uses TRT 11 strongly-typed Python API + TF32)
#   - Supports both cuda-python 12.x (`from cuda import cudart`) and 13.x (`from cuda.bindings import runtime`)
#
# Usage:
#   ./setup_ditto_trt_ec2_trt11.sh [--force-rebuild] [--test-img void-0.jpg] [--no-bench]
# ==============================================================================

DITTO_ROOT="${DITTO_ROOT:-/python/ditto-talkinghead}"
VENV_PY="${VENV_PY:-/python/.venv/bin/python}"
TRT_OUT_DIR="${TRT_OUT_DIR:-${DITTO_ROOT}/checkpoints/ditto_trt_custom}"
ONNX_DIR="${DITTO_ROOT}/checkpoints/ditto_onnx"
ONLINE_CFG="${DITTO_ROOT}/checkpoints/ditto_cfg/v0.4_hubert_cfg_trt_online.pkl"

FORCE_REBUILD=0
TEST_IMG="${DITTO_ROOT}/example/image.png"
RUN_BENCH=1

while [[ $# -gt 0 ]]; do
    case "$1" in
        --install-trt)   shift ;;  # Accepted for CLI compatibility; auto-checked below
        --force-rebuild) FORCE_REBUILD=1; shift ;;
        --no-bench)      RUN_BENCH=0; shift ;;
        --test-img)      TEST_IMG="${2:-}"; RUN_BENCH=1; shift 2 ;;
        -h|--help)
            echo "Usage: $0 [--force-rebuild] [--test-img /path/to/face.jpg] [--no-bench]"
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

echo "=== 1. Hardware & TensorRT 11 Probe ==="
GPU_NAME="$(nvidia-smi --query-gpu=name --format=csv,noheader | head -n1)"
COMPUTE_CAP="$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader | head -n1)"
CUDA_VER="$(nvidia-smi | grep -oE 'CUDA Version:[[:space:]]*[0-9.]+' | grep -oE '[0-9.]+' | head -n1 || echo '13.x')"
TRT_VER="$("$VENV_PY" -c 'import tensorrt as trt; print(trt.__version__)' 2>/dev/null || true)"

if [[ -z "$TRT_VER" ]]; then
    echo "[ERROR] tensorrt is not installed in ${VENV_PY}. Run: ${VENV_PY} -m pip install tensorrt-cu13 cuda-python onnx" >&2
    exit 1
fi

echo "  GPU         : ${GPU_NAME} (sm_${COMPUTE_CAP//./})"
echo "  CUDA Driver : ${CUDA_VER}"
echo "  TensorRT    : ${TRT_VER} (native 5D GridSample supported >= 11.2 — NO C++ plugin required)"
echo "  ONNX_DIR    : ${ONNX_DIR}"
echo "  TRT_OUT_DIR : ${TRT_OUT_DIR}"

# Ensure `onnx` is available for normalizing warp_network.onnx GridSample3D -> opset-20 GridSample
if ! "$VENV_PY" -c 'import onnx' >/dev/null 2>&1; then
    echo "[INFO] Installing onnx into ${VENV_PY} (pinning torch)..."
    TORCH_VER="$("$VENV_PY" -c 'import torch; print(torch.__version__)' 2>/dev/null || true)"
    CONSTRAINTS_ARG=()
    if [[ -n "$TORCH_VER" ]]; then
        echo "torch==${TORCH_VER}" > /tmp/ditto_torch_constraint.txt
        CONSTRAINTS_ARG=(-c /tmp/ditto_torch_constraint.txt)
    fi
    "$VENV_PY" -m pip install --upgrade onnx "${CONSTRAINTS_ARG[@]}"
fi

# Export pip-installed TensorRT shared library dir so runtime finds libnvinfer.so
TRT_LIB_DIR="$("$VENV_PY" -c 'import os, tensorrt_libs; print(os.path.dirname(tensorrt_libs.__file__))' 2>/dev/null || true)"
if [[ -n "$TRT_LIB_DIR" ]]; then
    export LD_LIBRARY_PATH="${TRT_LIB_DIR}:${LD_LIBRARY_PATH:-}"
fi

# Remove any stale incompatible TRT-8 plugin .so from TRT_OUT_DIR so runtime never tries to dlopen it
rm -f "${TRT_OUT_DIR}/libgrid_sample_3d_plugin.so"

echo ""
echo "=== 2. Upgrade core/utils/tensorrt_utils.py for TensorRT 11 + cuda-python 12/13 ==="
"$VENV_PY" - "$DITTO_ROOT" <<'PYEOF'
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
print(f"  [DONE] Upgraded {trt_utils} (execute_async_v3 + cuda-python 12/13 compatible)")
PYEOF

echo ""
echo "=== 3. Build Blackwell TensorRT 11.5 Engines (Strongly Typed + TF32 + Native 5D GridSample) ==="
"$VENV_PY" - "$DITTO_ROOT" "$ONNX_DIR" "$TRT_OUT_DIR" "$ONLINE_CFG" "$FORCE_REBUILD" <<'PYEOF'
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

# 1. Discover every .engine filename referenced in v0.4_hubert_cfg_trt_online.pkl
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

print(f"  Found {len(onnx_files)} ONNX files in {onnx_dir}")
print(f"  Config expects {len(expected_engines)} engines: {sorted(expected_engines)}")


def _map_engine_to_onnx(engine_name: str) -> Path | None:
    stem = engine_name[:-len(".engine")]
    # Try exact match, then strip _fp16 / _fp32 suffix
    candidates = [stem]
    for suf in ("_fp16", "_fp32"):
        if stem.endswith(suf):
            candidates.append(stem[:-len(suf)])
    for c in candidates:
        if c in onnx_by_stem:
            return onnx_by_stem[c]
    # Special fallback: hubert_fp32.engine -> hubert_streaming_fix_kv.onnx if hubert.onnx absent
    if stem.startswith("hubert"):
        for k, p in onnx_by_stem.items():
            if "hubert" in k:
                return p
    return None


def _normalize_gridsample3d_onnx(src_path: Path) -> Path:
    """
    Rewrites custom TRT-8 GridSample3D nodes (or opset < 20 5D GridSample nodes)
    to standard ONNX opset-20 GridSample so TensorRT 11.2+ compiles them natively
    with ZERO external C++ plugins.
    """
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

        # Resolve standard ONNX opset-20 GridSample attributes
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
            f"    [ONNX->TRT11] Normalized node '{node.name}': "
            f"{orig_op} (domain='{orig_domain}') -> native opset-20 GridSample "
            f"(mode={mode}, padding_mode={padding_mode}, align_corners={align_corners})"
        )

    if not modified:
        return src_path

    # Ensure standard ai.onnx opset is >= 20 (required for 5D GridSample in onnx-tensorrt 11.2+)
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
        print(f"    [ONNX->TRT11] Bumped ai.onnx opset {default_opset.version} -> 20 for 5D GridSample")
        default_opset.version = 20

    # Strip any custom plugin domain imports if present
    kept_imports = [
        imp for imp in model.opset_import
        if imp.domain in ("", "ai.onnx", "ai.onnx.ml")
    ]
    del model.opset_import[:]
    model.opset_import.extend(kept_imports)

    out_path = staged_dir / src_path.name
    onnx.save(model, str(out_path))
    return out_path


# Parse optional --minShapes/--optShapes/--maxShapes hints from Ditto's cvt_onnx_to_trt.py
def _parse_cvt_shape_hints() -> dict[str, dict[str, dict[str, tuple[int, ...]]]]:
    cvt_py = ditto_root / "scripts/cvt_onnx_to_trt.py"
    hints: dict[str, dict[str, dict[str, tuple[int, ...]]]] = {}
    if not cvt_py.is_file():
        return hints
    txt = cvt_py.read_text(encoding="utf-8", errors="ignore")
    # Look for inline trtexec shape specs if present
    for key in ("minShapes", "optShapes", "maxShapes"):
        for m in re.finditer(rf"--{key}=([^\s\"']+)", txt):
            spec = m.group(1)
            for item in spec.split(","):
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
    """Returns (min_shape, opt_shape, max_shape) for a tensor with any -1 dims."""
    if inp_name in shape_hints and all(
        k in shape_hints[inp_name] for k in ("minShapes", "optShapes", "maxShapes")
    ):
        h = shape_hints[inp_name]
        if len(h["optShapes"]) == len(shape):
            return h["minShapes"], h["optShapes"], h["maxShapes"]

    low_model = onnx_name.lower()
    low_inp = inp_name.lower()
    mins, opts, maxs = [], [], []
    rank = len(shape)

    for axis, d in enumerate(shape):
        if d > 0:
            mins.append(d)
            opts.append(d)
            maxs.append(d)
            continue

        # Dynamic dimension heuristic tuned to Ditto ONNX models
        if axis == 0 and ("hubert" not in low_model or rank > 1):
            # Batch dimension
            mins.append(1)
            opts.append(1)
            maxs.append(4)
        elif "hubert" in low_model:
            # 16 kHz audio samples: online chunksize=(3,5,2) uses 6480 samples; offline up to ~10s
            mins.append(640)
            opts.append(6480)
            maxs.append(160000)
        elif "lmdm" in low_model:
            # Temporal sequence length (default clip=80 frames)
            mins.append(1)
            opts.append(80)
            maxs.append(256)
        elif "det" in low_model or "blaze" in low_model:
            mins.append(1)
            opts.append(1)
            maxs.append(2)
        else:
            mins.append(1)
            opts.append(1)
            maxs.append(8)

    return tuple(mins), tuple(opts), tuple(maxs)


def _build_engine_trt11(onnx_path: Path, engine_path: Path) -> None:
    build_onnx = _normalize_gridsample3d_onnx(onnx_path)
    logger = trt.Logger(trt.Logger.WARNING)
    trt.init_libnvinfer_plugins(logger, "")

    builder = trt.Builder(logger)
    # In TensorRT 11.x, strong typing is always enabled by default; no legacy precision flags.
    network = builder.create_network(0)
    parser = trt.OnnxParser(network, logger)

    if not parser.parse_from_file(str(build_onnx)):
        errs = [str(parser.get_error(i)) for i in range(parser.num_errors)]
        raise RuntimeError(
            f"ONNX parse failed for {onnx_path.name}:\n  " + "\n  ".join(errs)
        )

    config = builder.create_builder_config()
    config.set_memory_pool_limit(trt.MemoryPoolType.WORKSPACE, 4 << 30)  # 4 GiB
    # Enable TF32 Tensor Cores on Blackwell (supported under TRT 11 strong typing)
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


# Build every engine required by v0.4_hubert_cfg_trt_online.pkl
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

print("[PASS] All TensorRT 11 engines built cleanly with native 5D GridSample (zero plugins).")
PYEOF

if [[ "$RUN_BENCH" -eq 1 && -n "$TEST_IMG" && -f "$TEST_IMG" ]]; then
    echo ""
    echo "=== 4. Online TensorRT 11 Smoke Benchmark (10 steps, 1.0s synthetic audio) ==="
    "$VENV_PY" - "$DITTO_ROOT" "$TRT_OUT_DIR" "$ONLINE_CFG" "$TEST_IMG" <<'PYEOF'
import sys, time
import numpy as np

ditto_root, trt_dir, cfg_pkl, img_path = sys.argv[1:5]
sys.path.insert(0, ditto_root)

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
echo "=== TensorRT 11.5 Blackwell Setup Complete ==="
echo "Next: restart run_g7_gemma.py on EC2 and test v5_delores_ui.py!"
