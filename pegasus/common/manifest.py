"""The cluster manifest: which port and which node each service gets in cluster mode.

``pegasus/cluster_manifest.json`` merges Gideon's per-service ports
(9101-9115, with 9110 left to Audio2faceServer) and node roles (void-0,
void-media, kiosk) with Beck's service list. ``PEGASUS_MANIFEST`` points at
another file if a host needs different ports.

Author: Luther (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

import functools
import json
import pathlib

from .config import env

DEFAULT_MANIFEST = pathlib.Path(__file__).resolve().parents[1] / "cluster_manifest.json"


def manifest_path() -> pathlib.Path:
    return pathlib.Path(env("MANIFEST") or DEFAULT_MANIFEST)


@functools.lru_cache(maxsize=4)
def _load(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def load_manifest() -> dict:
    return _load(str(manifest_path()))


def service_entry(key: str) -> dict:
    for entry in load_manifest()["services"]:
        if entry["key"] == key:
            return entry
    raise KeyError(f"[not_found] service {key!r} is not in {manifest_path()}")


def services_for_node(node: str) -> list[str]:
    """Service keys the manifest assigns to a node role."""
    return [e["key"] for e in load_manifest()["services"] if node in e.get("nodes", [])]


def reserved_ports() -> dict[int, str]:
    return {int(k): v for k, v in load_manifest()["pyro5"].get("reserved_ports", {}).items()}
