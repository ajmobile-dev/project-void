"""Base class for every Pyro5-exposed utility class.

Each service class:

* subclasses ``BeckService`` (alias ``PegasusService``) and is decorated with
  ``@Pyro5.api.expose`` when Pyro5 is installed (``expose`` below is a no-op
  otherwise, so the classes can be imported and unit-tested without Pyro5);
* marks public methods with ``@service_method`` so return values are always
  JSON/serpent serializable;
* imports heavy libraries (torch, transformers, datasets, psycopg2) inside the
  methods that need them, so a broker host without a GPU stack can still load
  and describe the service;
* declares its deployment ``tier`` ("broker", "gpu" or "media") and, for GPU
  services, ``min_vram_gb`` and ``requirements`` (importable module names) so
  ``health()`` and the preflight guard can say whether this host can run it.

Authors: Beck (Claude, Claude Code), 2026-11-26; tiers, schemas and
requirements added by Luther, 2026-11-27, from Gideon's node-role mapping.
"""

from __future__ import annotations

import importlib.util
import inspect
import platform
import time

from .config import node_name
from .schema import method_schema, summary
from .serialization import service_method

try:  # Pyro5 is optional for imports and tests
    import Pyro5.api as _pyro_api

    expose = _pyro_api.expose
except ImportError:  # pragma: no cover - exercised only where Pyro5 is absent
    _pyro_api = None

    def expose(obj):
        return obj


def service_methods(cls) -> dict:
    """name -> function for every public @service_method of a service class."""
    out = {}
    for name, member in inspect.getmembers(cls, predicate=inspect.isfunction):
        if not name.startswith("_") and getattr(member, "__beck_service_method__", False):
            out[name] = member
    return out


@expose
class BeckService:
    """Common health and introspection methods."""

    #: Pyro5 object id used by the launcher. Subclasses override it.
    object_id = "beck.service"
    #: Older object ids that earlier scripts registered, kept as aliases.
    legacy_object_ids: tuple[str, ...] = ()
    #: Deployment tier: "broker" (CPU, always on), "gpu" (void-0) or "media" (void-media / kiosk).
    tier = "broker"
    #: Importable modules this service needs for its main work (checked by health(), never imported).
    requirements: tuple[str, ...] = ()
    #: VRAM the service needs to be useful (0 = no GPU needed).
    min_vram_gb = 0.0

    def __init__(self) -> None:
        self._started = time.time()

    @service_method(risk="read")
    def health(self) -> dict:
        """Liveness and readiness: uptime, host, tier and which optional dependencies are importable."""
        missing = [m for m in self.requirements if importlib.util.find_spec(m) is None]
        return {
            "service": type(self).__name__,
            "object_id": self.object_id,
            "tier": self.tier,
            "node": node_name(),
            "uptime_s": round(time.time() - self._started, 3),
            "host": platform.node(),
            "python": platform.python_version(),
            "ready": not missing,
            "missing_dependencies": missing,
        }

    @service_method(risk="read")
    def describe(self) -> dict:
        """List the public methods with their signatures, JSON parameter schemas and summaries."""
        methods = {}
        for name, member in service_methods(type(self)).items():
            sig = str(inspect.signature(inspect.unwrap(member)))
            meta = getattr(member, "__pegasus_tool__", {}) or {}
            methods[name] = {
                "signature": sig.replace("(self, ", "(").replace("(self)", "()"),
                "summary": summary(member),
                "parameters": method_schema(member),
                "risk": meta.get("risk"),
            }
        return {"service": type(self).__name__, "object_id": self.object_id, "tier": self.tier,
                "min_vram_gb": self.min_vram_gb, "methods": methods}


#: Name used in new code; BeckService stays for existing imports.
PegasusService = BeckService
