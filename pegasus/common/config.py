"""Configuration from the environment, one prefix with a fallback.

Every Pegasus setting is read as ``PEGASUS_<NAME>`` first and ``BECK_<NAME>``
second, so hosts configured for Beck's gold standard keep working:

    env("DATA_ROOT")  ->  $PEGASUS_DATA_ROOT, else $BECK_DATA_ROOT, else default

Gideon's services loaded ``/etc/void/cluster.env`` on every start and failed
nowhere when it was missing, but the file is not part of any repository. Here
it is optional and explicit: ``load_cluster_env()`` reads it (or the file named
by ``PEGASUS_CLUSTER_ENV``) only when the launcher is asked to, and never
overrides a variable that is already set.

Author: Luther (Claude, Claude Code), 2026-11-27, merging Beck's and Gideon's
gold standards.
"""

from __future__ import annotations

import os
import pathlib
import socket

PREFIXES = ("PEGASUS_", "BECK_")
CLUSTER_ENV_FILES = ("/etc/void/cluster.env", "/etc/delores/cluster.env")


def env(name: str, default: str | None = None) -> str | None:
    """``PEGASUS_<name>``, else ``BECK_<name>``, else ``default`` (empty values count as unset)."""
    for prefix in PREFIXES:
        value = os.environ.get(prefix + name)
        if value not in (None, ""):
            return value
    return default


def env_int(name: str, default: int) -> int:
    value = env(name)
    return int(value) if value is not None else default


def env_float(name: str, default: float) -> float:
    value = env(name)
    return float(value) if value is not None else default


def env_bool(name: str, default: bool = False) -> bool:
    value = env(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def env_list(name: str, sep: str = ",", default: str = "") -> list[str]:
    return [item.strip() for item in (env(name) or default).split(sep) if item.strip()]


def parse_env_file(text: str) -> dict[str, str]:
    """KEY=VALUE lines; blank lines, comments and lines without '=' are skipped; quotes are stripped."""
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):]
        key, value = line.split("=", 1)
        key = key.strip()
        if key:
            out[key] = value.strip().strip('"').strip("'")
    return out


def load_cluster_env(paths: tuple[str, ...] | None = None) -> dict[str, str]:
    """Load the first readable cluster env file without overriding variables that are already set.

    Returns the variables that were added. A missing file is not an error.
    """
    candidates = paths or ((os.environ["PEGASUS_CLUSTER_ENV"],) if os.environ.get("PEGASUS_CLUSTER_ENV")
                           else CLUSTER_ENV_FILES)
    added: dict[str, str] = {}
    for candidate in candidates:
        p = pathlib.Path(candidate)
        if not p.is_file():
            continue
        for key, value in parse_env_file(p.read_text(encoding="utf-8")).items():
            if key not in os.environ:
                os.environ[key] = value
                added[key] = value
        break
    return added


def node_name() -> str:
    """This host's role name in the cluster manifest (void-0, void-media, kiosk...)."""
    return (env("NODE_NAME") or os.environ.get("VOID_NODE_NAME") or os.environ.get("DELORES_NODE_NAME")
            or socket.gethostname())
