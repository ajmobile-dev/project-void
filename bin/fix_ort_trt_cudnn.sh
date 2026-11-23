#!/usr/bin/env bash
set -euo pipefail

SITE_PKGS=$(python -c 'import onnxruntime, pathlib; print(pathlib.Path(onnxruntime.__file__).resolve().parent.parent)')
ORT_CAPI="${SITE_PKGS}/onnxruntime/capi"

echo "=== [1/3] Installing cached tensorrt-cu13-libs<11 and nvidia-cudnn-cu13 ==="
pip install "tensorrt-cu13-libs<11" nvidia-cudnn-cu13

echo "=== [2/3] Creating libcudnn.so symlink & registering with ldconfig ==="
CUDNN_LIB="${SITE_PKGS}/nvidia/cudnn/lib"
if [[ -d "${CUDNN_LIB}" ]] && [[ ! -e "${CUDNN_LIB}/libcudnn.so" ]]; then
  TARGET_SO=$(ls "${CUDNN_LIB}"/libcudnn.so.9* 2>/dev/null | head -n1 || true)
  if [[ -n "${TARGET_SO}" ]]; then
    ln -sf "$(basename "${TARGET_SO}")" "${CUDNN_LIB}/libcudnn.so"
    echo "Linked ${CUDNN_LIB}/libcudnn.so -> $(basename "${TARGET_SO}")"
  fi
fi

{
  for d in /usr/local/cuda/lib64 "${SITE_PKGS}/tensorrt_libs" "${SITE_PKGS}"/nvidia/*/lib; do
    [[ -d "$d" ]] && realpath "$d"
  done
} | sort -u | sudo tee /etc/ld.so.conf.d/99-python-venv-nvidia.conf > /dev/null

sudo ldconfig

echo "=== [3/3] Verifying shared library resolution ==="
ldd "${ORT_CAPI}/libonnxruntime_providers_tensorrt.so" | grep -E 'nvinfer|not found' || true
ldconfig -p | grep -E 'libnvinfer\.so\.10|libcudnn\.so' | head -n 6

echo "=== Running 60 FPS Audio2Face-3D smoke test (first TRT compile takes ~30-60s) ==="
A2F_TARGET_FPS=60 A2F_RENDER_RES=720 /python/custom_libs/Audio2faceServer.py --test
