"""Shared plumbing: serialization, paths and the Pyro5 service base class."""

from .formatting import format_duration, format_large_number, format_size
from .paths import data_root, ensure_dir, remove, resolve
from .pyro_service import BeckService, expose
from .serialization import service_method, to_jsonable, unwrap_pyro_bytes, wrap_bytes

__all__ = [
    "BeckService",
    "data_root",
    "ensure_dir",
    "expose",
    "format_duration",
    "format_large_number",
    "format_size",
    "remove",
    "resolve",
    "service_method",
    "to_jsonable",
    "unwrap_pyro_bytes",
    "wrap_bytes",
]
