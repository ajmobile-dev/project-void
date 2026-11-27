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
    requirements = ("psutil",)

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

    # ---- merged from Gideon's SystemUtility (Luther, 2026-11-27) --------------------------------
    @service_method(risk="read")
    def metrics(self, disk_path: str = "/") -> dict:
        """One snapshot: RAM, CPU load, disk usage and per-GPU free/total memory (Gideon's get_system_metrics)."""
        import shutil

        from pegasus.common import node_name
        from pegasus.common.preflight import gpu_inventory

        du = shutil.disk_usage(disk_path)
        out = {"node": node_name(), "cpu_count": os.cpu_count(), "memory": self.memory(),
               "disk": {"path": disk_path, "total_bytes": du.total, "free_bytes": du.free,
                        "percent_used": round(100 * (du.total - du.free) / du.total, 1)},
               "gpus": gpu_inventory()}
        try:
            import psutil

            out["cpu_percent"] = psutil.cpu_percent(interval=0.1)
        except ImportError:
            out["load_average"] = list(os.getloadavg())
        return out

    @service_method(risk="read")
    def estimate_pretraining_time(self, num_parameters: int, num_tokens: int, peak_tflops: float = 150.0,
                                  mfu: float = 0.35) -> dict:
        """Wall-clock estimate from C = 6*N*D at a given peak TFLOP/s and model-FLOPs utilisation (Gideon)."""
        if num_parameters <= 0 or num_tokens <= 0 or peak_tflops <= 0 or not 0 < mfu <= 1:
            raise ValueError("[bad_argument] need positive parameters, tokens, TFLOP/s and 0 < mfu <= 1")
        flops = 6.0 * num_parameters * num_tokens
        seconds = flops / (peak_tflops * 1e12 * mfu)
        return {"total_flops": flops, "achieved_tflops": round(peak_tflops * mfu, 2), "seconds": round(seconds, 1),
                "hours": round(seconds / 3600, 3), "days": round(seconds / 86400, 4),
                "chinchilla_tokens": 20 * num_parameters,
                "fraction_of_chinchilla": round(num_tokens / (20 * num_parameters), 4)}

    @service_method(risk="read")
    def preflight(self, num_parameters: int = 0, workload: str = "inference_bf16", need_cuda: bool = False,
                  service: str | None = None) -> dict:
        """Can this host run a job? Structured [needs_gpu] / [insufficient_vram] / [insufficient_ram] diagnostics.

        Give num_parameters and a workload (inference_bf16, inference_4bit, lora_bf16, qlora_4bit,
        full_train, ...) to size the check, and/or a service key to add its tier and manifest nodes.
        """
        from pegasus.common import node_name
        from pegasus.common import preflight as pf

        need = pf.estimate_gb(num_parameters, workload) if num_parameters else 0.0
        report = pf.check(need_cuda=need_cuda, vram_gb=need, ram_gb=need)
        report.update(estimate_gb=need, workload=workload, node=node_name())
        if service:
            from pegasus.common.manifest import service_entry

            entry = service_entry(service)
            report["service"] = {"key": service, "nodes": entry.get("nodes", []), "port": entry["port"],
                                 "runs_on_this_node": node_name() in entry.get("nodes", [])}
        return report

    @service_method(risk="read")
    def cluster_layout(self, node: str | None = None) -> dict:
        """The cluster manifest: every service's port and nodes, or the services assigned to one node."""
        from pegasus.common.manifest import load_manifest, services_for_node

        m = load_manifest()
        if node:
            return {"node": node, "services": services_for_node(node)}
        return {"nodes": m["nodes"], "services": m["services"], "reserved_ports": m["pyro5"]["reserved_ports"]}

