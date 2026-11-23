#!/usr/bin/env bash
set -euo pipefail

sudo dnf install -y turbojpeg-devel
pip install -q PyTurboJPEG trimesh huggingface_hub

mkdir -p /python/core_models/a2f_v3 /python/trt_cache

if command -v hf >/dev/null 2>&1; then
  hf download nvidia/Audio2Face-3D-v3.0 --local-dir /python/core_models/a2f_v3
else
  python -c 'from huggingface_hub import snapshot_download; snapshot_download("nvidia/Audio2Face-3D-v3.0", local_dir="/python/core_models/a2f_v3")'
fi

echo "=== FILES ==="
ls -lh /python/core_models/a2f_v3
echo "=== network_info.json ==="
cat /python/core_models/a2f_v3/network_info.json
echo ""
echo "=== ONNX TENSORS ==="
python -c '
import onnxruntime as ort
sess = ort.InferenceSession("/python/core_models/a2f_v3/network.onnx", providers=["CPUExecutionProvider"])
print("INPUTS :", [(i.name, i.shape, i.type) for i in sess.get_inputs()])
print("OUTPUTS:", [(o.name, o.shape, o.type) for o in sess.get_outputs()])
'
