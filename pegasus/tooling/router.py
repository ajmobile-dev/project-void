"""ToolRouter: one entry point for an LLM to call any Pegasus tool safely.

``call(name, arguments, confirm=False)`` looks the tool up in the registry,
validates the arguments against its schema, enforces the risk policy
(destructive tools need confirm=True) and runs it, either in-process or over
Pyro5 against a running launcher (``remote="127.0.0.1:5440"``, or
``PEGASUS_TOOLS_REMOTE``). It never raises for a bad call: it returns
``{"ok": false, "code": ..., "error": ...}`` so the model can read the
problem and try again.

``ToolRouterService`` (``pegasus.tools``) exposes the same thing over Pyro5,
so FunctionGemma's router or any client can list tools in the format it
needs and call them through one object.

Author: Luther (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

import json
import threading

from pegasus.common import BeckService, env, expose, service_method
from pegasus.common.errors import error, error_code
from pegasus.common.schema import validate

from .registry import RISK_ORDER, build_registry, split_name


class ToolRouter:
    def __init__(self, services: list[str] | None = None, max_risk: str = "destructive", remote: str | None = None,
                 instances: dict | None = None) -> None:
        self.registry = build_registry(services, max_risk)
        self.remote = remote if remote is not None else env("TOOLS_REMOTE")
        self._instances = dict(instances or {})
        self._lock = threading.Lock()

    def _target(self, service: str):
        from pegasus.launcher.serve import SERVICES, load_class

        cls = load_class(SERVICES[service])
        if self.remote:
            import Pyro5.api

            return Pyro5.api.Proxy(f"PYRO:{cls.object_id}@{self.remote}")
        with self._lock:
            if service not in self._instances:
                self._instances[service] = cls()
            return self._instances[service]

    def call(self, name: str, arguments: dict | None = None, confirm: bool = False) -> dict:
        arguments = dict(arguments or {})
        try:
            spec = self.registry.get(name)
            if spec is None:
                split_name(name)
                raise error("unknown_tool", f"{name!r} is not available here")
            if spec.risk == "destructive":
                confirm = bool(arguments.pop("confirm", False)) or confirm
                if not confirm:
                    raise error("needs_confirmation",
                                f"{name} is destructive; repeat the call with confirm=true once the user agrees")
            problems = validate(arguments, spec.parameters)
            if problems:
                raise error("bad_argument", "; ".join(problems))
            if spec.native_confirm and spec.risk == "destructive":
                arguments["confirm"] = True
            target = self._target(spec.service)
            result = getattr(target, spec.method)(**arguments)
            if self.remote:
                target._pyroRelease()
            return {"ok": True, "tool": name, "risk": spec.risk, "result": result}
        except Exception as exc:  # reported to the model, not raised
            return {"ok": False, "tool": name, "code": error_code(exc) or type(exc).__name__,
                    "error": str(exc)[:2000]}

    def call_json(self, name: str, arguments: dict | None = None, confirm: bool = False) -> str:
        return json.dumps(self.call(name, arguments, confirm), default=str)


@expose
class ToolRouterService(BeckService):
    object_id = "pegasus.tools"

    def __init__(self, router: ToolRouter | None = None) -> None:
        super().__init__()
        self._router = router

    def _r(self) -> ToolRouter:
        if self._router is None:
            self._router = ToolRouter()
        return self._router

    @service_method(risk="read")
    def list_tools(self, format: str = "openai", services: list[str] | None = None,
                   max_risk: str = "write") -> list:
        """Tool definitions for an LLM: format "openai" (function calling), "mcp", "names" or "full"."""
        from .export import to_mcp_tools, to_openai_tools

        if max_risk not in RISK_ORDER:
            raise ValueError(f"[bad_argument] max_risk must be one of {sorted(RISK_ORDER)}")
        specs = [s for s in self._r().registry.values()
                 if RISK_ORDER[s.risk] <= RISK_ORDER[max_risk] and (not services or s.service in services)]
        if format == "openai":
            return to_openai_tools(specs)
        if format == "mcp":
            return to_mcp_tools(specs)
        if format == "names":
            return sorted(s.name for s in specs)
        if format == "full":
            return [s.as_dict() for s in specs]
        raise ValueError("[bad_argument] format must be openai, mcp, names or full")

    @service_method(risk="write")
    def call_tool(self, name: str, arguments: dict | None = None, confirm: bool = False) -> dict:
        """Validate and run one tool; destructive tools need confirm=true. Errors come back as {"ok": false, ...}."""
        return self._r().call(name, arguments, confirm)
