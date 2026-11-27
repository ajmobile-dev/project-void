"""SystemUtils: memory, address-space limits and GPU information.

Consolidates models/ram_utils.py (psutil memory), generic_stuff/mem_chrck.py
and the RLIMIT_AS printout at the top of start.dataset_server.

Author: Beck (Claude, Claude Code), 2026-11-26.
"""

from __future__ import annotations

import os
import platform

from pegasus.common import BeckService, expose, format_size, service_method


@expose
class SystemUtils(BeckService):
    object_id = "pegasus.system"

    @service_method
    def memory(self) -> dict:
        """Total/available memory in bytes and percent used (psutil, else /proc/meminfo)."""
        try:
            import psutil

            vm = psutil.virtual_memory()
            total, available, percent = vm.total, vm.available, vm.percent
        except ImportError:
            info = {}
            with open("/proc/meminfo") as fh:
                for line in fh:
                    key, value = line.split(":", 1)
                    info[key] = int(value.split()[0]) * 1024
            total, available = info["MemTotal"], info.get("MemAvailable", info["MemFree"])
            percent = round(100 * (total - available) / total, 1)
        return {
            "total_bytes": total,
            "available_bytes": available,
            "percent_used": percent,
            "available_human": format_size(available),
        }

    @service_method
    def address_space_limit(self) -> dict:
        """Current RLIMIT_AS soft and hard limits (-1 means unlimited)."""
        import resource

        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        return {"soft": soft, "hard": hard,
                "soft_human": "unlimited" if soft < 0 else format_size(soft)}

    @service_method
    def set_address_space_limit(self, gigabytes: float) -> dict:
        """Lower this process's RLIMIT_AS soft limit (old set_memory_max)."""
        import resource

        if gigabytes <= 0:
            raise ValueError("[bad_argument] gigabytes must be > 0")
        _, hard = resource.getrlimit(resource.RLIMIT_AS)
        soft = int(gigabytes * 1024 ** 3)
        if hard >= 0:
            soft = min(soft, hard)
        resource.setrlimit(resource.RLIMIT_AS, (soft, hard))
        return self.address_space_limit()

    @service_method
    def cpu(self) -> dict:
        return {"cpu_count": os.cpu_count(), "machine": platform.machine(), "system": platform.system()}

    @service_method
    def gpus(self) -> list[dict]:
        """CUDA devices visible to torch (empty list without torch or CUDA)."""
        try:
            import torch
        except ImportError:
            return []
        if not torch.cuda.is_available():
            return []
        out = []
        for i in range(torch.cuda.device_count()):
            props = torch.cuda.get_device_properties(i)
            free, total = torch.cuda.mem_get_info(i)
            out.append({"index": i, "name": props.name, "total_bytes": total, "free_bytes": free,
                        "bf16": bool(torch.cuda.is_bf16_supported())})
        return out
