"""The tool registry: one ToolSpec per public service method, built by introspection.

Names are ``<service>__<method>`` (for example ``weather__current``), which
fits both OpenAI-style function names (``^[A-Za-z0-9_-]{1,64}$``) and MCP.
Descriptions come from the docstrings, parameter schemas from the type hints
(pegasus.common.schema), and risk from the decorator or the policy table.

Author: Luther (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

import dataclasses
import inspect

from pegasus.common.pyro_service import service_methods
from pegasus.common.schema import method_schema

from . import policy

SEPARATOR = "__"
SKIP_METHODS = {"health", "describe"}
RISK_ORDER = {"read": 0, "write": 1, "destructive": 2}


@dataclasses.dataclass(frozen=True)
class ToolSpec:
    name: str
    service: str
    method: str
    description: str
    parameters: dict
    risk: str
    open_world: bool
    idempotent: bool
    tier: str
    native_confirm: bool = False  # the method itself takes confirm= (e.g. aws.start returns a plan without it)

    def as_dict(self) -> dict:
        return dataclasses.asdict(self)


def tool_name(service: str, method: str) -> str:
    return f"{service}{SEPARATOR}{method}"


def split_name(name: str) -> tuple[str, str]:
    service, sep, method = name.partition(SEPARATOR)
    if not sep or not service or not method:
        raise KeyError(f"[unknown_tool] {name!r} is not '<service>{SEPARATOR}<method>'")
    return service, method


def _description(func, service: str, risk: str) -> str:
    doc = inspect.getdoc(inspect.unwrap(func)) or ""
    text = " ".join(doc.split("\n\n")[0].split()) or f"{service} {func.__name__}"
    if risk == "destructive":
        text += " DESTRUCTIVE: requires confirm=true."
    return text[:1024]


def specs_for_class(service: str, cls) -> list[ToolSpec]:
    out = []
    for method, func in sorted(service_methods(cls).items()):
        if method in SKIP_METHODS:
            continue
        meta = getattr(func, "__pegasus_tool__", {}) or {}
        risk = policy.classify(service, method, meta.get("risk"))
        params = method_schema(func)
        native_confirm = "confirm" in params.get("properties", {})
        if risk == "destructive":
            confirm = {"type": "boolean", "default": False, "description": "Must be true to run this destructive tool."}
            params = {**params, "properties": {**params.get("properties", {}), "confirm": confirm}}
        out.append(ToolSpec(
            name=tool_name(service, method), service=service, method=method,
            description=_description(func, service, risk), parameters=params, risk=risk,
            open_world=policy.open_world(service, method, meta.get("open_world")),
            idempotent=bool(meta.get("idempotent")) if meta.get("idempotent") is not None else risk == "read",
            tier=getattr(cls, "tier", "broker"), native_confirm=native_confirm))
    return out


def build_registry(services: list[str] | None = None, max_risk: str = "write") -> dict[str, ToolSpec]:
    """name -> ToolSpec for the chosen services (default: all), up to a risk level (read < write < destructive)."""
    from pegasus.launcher.serve import SERVICES, load_class

    if max_risk not in RISK_ORDER:
        raise ValueError(f"[bad_argument] max_risk must be one of {sorted(RISK_ORDER)}")
    names = services or [s for s in SERVICES if s != "tools"]
    unknown = [s for s in names if s not in SERVICES]
    if unknown:
        raise KeyError(f"[unknown_tool] unknown services {unknown}")
    registry = {}
    for service in names:
        for spec in specs_for_class(service, load_class(SERVICES[service])):
            if RISK_ORDER[spec.risk] <= RISK_ORDER[max_risk]:
                registry[spec.name] = spec
    return registry
