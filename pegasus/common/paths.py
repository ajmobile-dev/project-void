"""Path handling: one configurable data root instead of hard-coded /python paths.

The old scripts wrote to /python/..., /storage/..., /archived_datasets/... and
/documents/... directly. Every service now resolves paths under a single data
root:

* ``PEGASUS_DATA_ROOT`` (environment variable), else
* ``BECK_DATA_ROOT`` (the gold-standard name, still honoured), else
* ``~/pegasus_data``.

Relative paths are resolved under the root. Absolute paths are allowed only if
they are inside the root or inside one of the extra directories listed in
``PEGASUS_ALLOWED_DIRS`` / ``BECK_ALLOWED_DIRS`` (colon separated), so a remote caller cannot read or
delete arbitrary files through a Pyro5 method.

Author: Beck (Claude, Claude Code), 2026-11-26. Environment names unified by Luther, 2026-11-27.
"""

from __future__ import annotations

import os
import pathlib
import shutil

from .config import env


def data_root() -> pathlib.Path:
    root = pathlib.Path(env("DATA_ROOT", "~/pegasus_data")).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def allowed_roots() -> list[pathlib.Path]:
    roots = [data_root()]
    for extra in (env("ALLOWED_DIRS") or "").split(":"):
        if extra.strip():
            roots.append(pathlib.Path(extra).expanduser().resolve())
    return roots


def resolve(path: str | os.PathLike, *, must_exist: bool = False) -> pathlib.Path:
    """Resolve ``path`` under the data root and refuse anything outside it."""
    p = pathlib.Path(path).expanduser()
    if not p.is_absolute():
        p = data_root() / p
    p = p.resolve()
    if not any(p == r or r in p.parents for r in allowed_roots()):
        raise PermissionError(f"[path_not_allowed] {p} is outside the data root and the allowed directories")
    if must_exist and not p.exists():
        raise FileNotFoundError(f"[not_found] {p}")
    return p


def model_ref(name: str) -> str:
    """Resolve a model/tokenizer reference: a local directory, else a Hub id.

    Names starting with '/', '~' or '.' are paths and must exist inside the
    allowed roots. Other names are tried as a directory under the data root
    first (e.g. 'models/llama_83M') and otherwise passed to Hugging Face as a
    Hub id (e.g. 'gpt2', 'meta-llama/Llama-3.2-1B').
    """
    if name.startswith(("/", "~", ".")):
        return str(resolve(name, must_exist=True))
    local = resolve(name)
    return str(local) if local.is_dir() else name


def ensure_dir(path: str | os.PathLike) -> pathlib.Path:
    p = resolve(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def remove(path: str | os.PathLike) -> bool:
    """Delete a file or directory inside the data root. Returns True if removed."""
    p = resolve(path)
    if p in allowed_roots():
        raise PermissionError("[path_not_allowed] refusing to delete a data root")
    if p.is_dir():
        shutil.rmtree(p)
        return True
    if p.exists():
        p.unlink()
        return True
    return False
