"""Resource preflight: check RAM and VRAM before loading a model, not after the OOM.

GPU services call ``require(...)`` before loading weights. It returns a
structured report when the host can run the job and raises a coded error
when it cannot:

* ``[needs_gpu]``: the job needs CUDA (4-bit QLoRA, bf16 training) and this
  host has none;
* ``[insufficient_vram]``: the largest free GPU has less memory than the
  estimate;
* ``[insufficient_ram]``: CPU-only jobs that would not fit in available RAM.

The estimates are deliberately simple byte-per-parameter rules (Gideon's
~20 bytes/parameter for full AdamW training, 2 bytes for bf16 weights,
about 0.6 for 4-bit), with 20% headroom. ``PEGASUS_SKIP_PREFLIGHT=1``
turns the checks off for a host where the operator knows better.

Author: Luther (Claude, Claude Code), 2026-11-27, combining Beck's
SystemUtils telemetry with Gideon's cluster_manifest node roles.
"""

from __future__ import annotations

from .config import env_bool
from .errors import error

GB = 1024 ** 3
#: bytes per parameter by workload
BYTES_PER_PARAM = {
    "inference_bf16": 2.0,
    "inference_fp32": 4.0,
    "inference_4bit": 0.6,
    "lora_bf16": 2.4,      # frozen bf16 weights + adapter, activations extra
    "lora_fp32": 4.4,
    "qlora_4bit": 0.9,
    "full_train": 20.0,     # bf16 weights + fp32 master + AdamW moments + grads
    "full_train_fp32": 16.0,
}
HEADROOM = 1.2


def estimate_gb(num_parameters: int, workload: str) -> float:
    if workload not in BYTES_PER_PARAM:
        raise error("bad_argument", f"workload must be one of {sorted(BYTES_PER_PARAM)}")
    return round(num_parameters * BYTES_PER_PARAM[workload] * HEADROOM / GB, 3)


def gpu_inventory() -> list[dict]:
    """Free and total memory per CUDA device (empty without torch or CUDA)."""
    try:
        import torch
    except ImportError:
        return []
    if not torch.cuda.is_available():
        return []
    out = []
    for i in range(torch.cuda.device_count()):
        free, total = torch.cuda.mem_get_info(i)
        out.append({"index": i, "name": torch.cuda.get_device_properties(i).name,
                    "free_gb": round(free / GB, 3), "total_gb": round(total / GB, 3)})
    return out


def available_ram_gb() -> float | None:
    try:
        import psutil

        return round(psutil.virtual_memory().available / GB, 3)
    except ImportError:
        try:
            with open("/proc/meminfo") as fh:
                for line in fh:
                    if line.startswith("MemAvailable:"):
                        return round(int(line.split()[1]) * 1024 / GB, 3)
        except OSError:
            return None
    return None


def check(need_cuda: bool = False, vram_gb: float = 0.0, ram_gb: float = 0.0) -> dict:
    """Report whether this host meets the requirements, without raising."""
    gpus = gpu_inventory()
    ram = available_ram_gb()
    problems = []
    if need_cuda and not gpus:
        problems.append(("needs_gpu", "this job needs a CUDA GPU and none is visible"))
    if gpus and vram_gb:
        best = max(g["free_gb"] for g in gpus)
        if best < vram_gb:
            problems.append(("insufficient_vram", f"needs ~{vram_gb} GB of VRAM, largest free GPU has {best} GB"))
    if not gpus and ram_gb and ram is not None and ram < ram_gb:
        problems.append(("insufficient_ram", f"needs ~{ram_gb} GB of RAM, {ram} GB available"))
    return {"ok": not problems, "problems": [{"code": c, "message": m} for c, m in problems],
            "gpus": gpus, "available_ram_gb": ram, "need_cuda": need_cuda, "vram_gb": vram_gb, "ram_gb": ram_gb,
            "skipped": False}


def require(need_cuda: bool = False, vram_gb: float = 0.0, ram_gb: float = 0.0) -> dict:
    """Like check(), but raise the first problem as a coded error."""
    if env_bool("SKIP_PREFLIGHT"):
        return {"ok": True, "skipped": True}
    report = check(need_cuda, vram_gb, ram_gb)
    if not report["ok"]:
        first = report["problems"][0]
        raise error(first["code"], first["message"])
    return report


def for_parameters(num_parameters: int, workload: str, need_cuda: bool = False) -> dict:
    """require() sized from a parameter count: VRAM when CUDA is present, RAM otherwise."""
    need = estimate_gb(num_parameters, workload)
    report = require(need_cuda=need_cuda, vram_gb=need, ram_gb=need)
    report["estimate_gb"] = need
    report["workload"] = workload
    return report
