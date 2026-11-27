"""Base class for every Pyro5-exposed utility class.

Each service class:

* subclasses ``BeckService`` and is decorated with ``@Pyro5.api.expose`` when
  Pyro5 is installed (``expose`` below is a no-op otherwise, so the classes
  can be imported and unit-tested without Pyro5);
* marks public methods with ``@service_method`` so return values are always
  JSON/serpent serializable;
* imports heavy libraries (torch, transformers, datasets, psycopg2) inside the
  methods that need them, so a broker host without a GPU stack can still load
  and describe the service.

Author: Beck (Claude, Claude Code), 2026-11-26.
"""

from __future__ import annotations

import inspect
import platform
import time

from .serialization import service_method

try:  # Pyro5 is optional for imports and tests
    import Pyro5.api as _pyro_api

    expose = _pyro_api.expose
except ImportError:  # pragma: no cover - exercised only where Pyro5 is absent
    _pyro_api = None

    def expose(obj):
        return obj


@expose
class BeckService:
    """Common health and introspection methods."""

    #: Pyro5 object id used by the launcher. Subclasses override it.
    object_id = "pegasus.service"
    #: Older object ids that earlier scripts registered, kept as aliases.
    legacy_object_ids: tuple[str, ...] = ()

    def __init__(self) -> None:
        self._started = time.time()

    @service_method
    def health(self) -> dict:
        return {
            "service": type(self).__name__,
            "object_id": self.object_id,
            "uptime_s": round(time.time() - self._started, 3),
            "host": platform.node(),
            "python": platform.python_version(),
        }

    @service_method
    def describe(self) -> dict:
        """List the public methods with their signatures and first docstring line."""
        methods = {}
        for name, member in inspect.getmembers(type(self), predicate=inspect.isfunction):
            if name.startswith("_") or not getattr(member, "__beck_service_method__", False):
                continue
            doc = (inspect.getdoc(member) or "").splitlines()
            methods[name] = {
                "signature": str(inspect.signature(member)).replace("(self, ", "(").replace("(self)", "()"),
                "summary": doc[0] if doc else "",
            }
        return {"service": type(self).__name__, "object_id": self.object_id, "methods": methods}
