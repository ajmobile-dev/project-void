"""LLM tooling layer: registry, risk policy, router, exports, MCP bridge (Luther, 2026-11-27)."""

from __future__ import annotations

import asyncio
import json
import threading

import pytest

from pegasus.tooling import policy
from pegasus.tooling.export import generate_function_lib, to_mcp_tools, to_openai_tools
from pegasus.tooling.export import main as export_main
from pegasus.tooling.registry import build_registry, split_name, tool_name
from pegasus.tooling.router import ToolRouter, ToolRouterService


def test_policy_classification():
    assert policy.classify("files", "remove") == "destructive"
    assert policy.classify("aws", "start") == "destructive"
    assert policy.classify("weather", "current") == "read"
    assert policy.classify("x", "frobnicate") == "write"  # unknown is never assumed harmless
    assert policy.classify("files", "remove", declared="read") == "read"  # the decorator wins
    assert policy.classify("media", "remove_silences") == "write"


def test_registry_defaults_exclude_destructive():
    default = build_registry()
    everything = build_registry(max_risk="destructive")
    assert "files__remove" not in default and "files__remove" in everything
    assert "weather__current" in default
    assert all(s.risk != "destructive" for s in default.values())
    spec = everything["files__remove"]
    assert spec.parameters["properties"]["confirm"]["type"] == "boolean" and "DESTRUCTIVE" in spec.description
    assert tool_name("a", "b") == "a__b" and split_name("a__b") == ("a", "b")
    with pytest.raises(KeyError):
        split_name("nounderscore")
    for name in everything:
        assert len(name) <= 64 and name.replace("_", "").isalnum()


def test_every_tool_has_a_description_and_object_schema():
    for spec in build_registry(max_risk="destructive").values():
        assert spec.description and spec.parameters["type"] == "object", spec.name
        json.dumps(spec.as_dict())


def test_router_validation_and_confirmation(data_root):
    router = ToolRouter(["files", "time"])
    assert router.call("files__make_dirs", {"path": "a/b"})["ok"]
    refused = router.call("files__remove", {"path": "a/b"})
    assert refused == {"ok": False, "tool": "files__remove", "code": "needs_confirmation",
                       "error": refused["error"]}
    assert (data_root / "a" / "b").exists()
    assert router.call("files__remove", {"path": "a/b", "confirm": True})["ok"]
    assert not (data_root / "a" / "b").exists()
    assert router.call("files__list_files", {"directory": 3})["code"] == "bad_argument"
    assert router.call("files__list_files", {})["code"] == "bad_argument"
    assert router.call("nope__tool")["code"] == "unknown_tool"
    assert router.call("files__read_text", {"path": "/etc/hostname"})["code"] == "path_not_allowed"
    assert json.loads(router.call_json("time__convert", {"iso_datetime": "2026-11-27T18:00:00+00:00",
                                                         "to_tz": "UTC"}))["ok"]


def test_router_passes_confirm_to_methods_that_take_it():
    class FakeAws:
        def start(self, name_or_id, region=None, confirm=False, wait=True):
            return {"started": name_or_id, "confirm": confirm}

    router = ToolRouter(["aws"], instances={"aws": FakeAws()})
    assert router.call("aws__start", {"name_or_id": "ubuntu-0"})["code"] == "needs_confirmation"
    ok = router.call("aws__start", {"name_or_id": "ubuntu-0"}, confirm=True)
    assert ok["ok"] and ok["result"] == {"started": "ubuntu-0", "confirm": True}


def test_router_limited_by_max_risk():
    router = ToolRouter(["files"], max_risk="read")
    assert router.call("files__make_dirs", {"path": "x"})["code"] == "unknown_tool"


def test_exports_have_the_expected_shapes():
    specs = list(build_registry(["weather", "files"], "destructive").values())
    openai = to_openai_tools(specs)
    assert openai[0]["type"] == "function" and {"name", "description", "parameters"} <= set(openai[0]["function"])
    mcp = {t["name"]: t for t in to_mcp_tools(specs)}
    assert mcp["files__remove"]["annotations"]["destructiveHint"] is True
    assert mcp["weather__current"]["annotations"]["readOnlyHint"] is True
    assert mcp["weather__current"]["annotations"]["openWorldHint"] is True


def test_generated_function_lib_runs(tmp_path, data_root):
    out = tmp_path / "pegasus_tools.py"
    assert export_main(["--format", "pylib", "--services", "files,time", "--max-risk", "destructive",
                        "--out", str(out)]) == 0
    ns: dict = {}
    exec(compile(out.read_text(), str(out), "exec"), ns)
    assert {t["function"]["name"] for t in ns["TOOLS"]} >= {"files__make_dirs", "time__now"}
    assert json.loads(ns["files__make_dirs"]("made"))["ok"] and (data_root / "made").is_dir()
    assert json.loads(ns["files__remove"]("made"))["code"] == "needs_confirmation"
    assert json.loads(ns["files__remove"]("made", confirm=True))["ok"]
    compile(generate_function_lib(build_registry(max_risk="destructive").values()), "all", "exec")


def test_export_cli_json(capsys):
    assert export_main(["--format", "mcp", "--services", "time", "--max-risk", "read"]) == 0
    tools = json.loads(capsys.readouterr().out)
    assert tools and all(t["annotations"]["readOnlyHint"] for t in tools)


def test_tool_router_service_over_pyro(data_root):
    pyro_api = pytest.importorskip("Pyro5.api")
    daemon = pyro_api.Daemon(host="127.0.0.1", port=0)
    uri = daemon.register(ToolRouterService(ToolRouter(["files", "time"])), objectId="pegasus.tools")
    thread = threading.Thread(target=daemon.requestLoop, daemon=True)
    thread.start()
    try:
        with pyro_api.Proxy(uri) as tools:
            names = tools.list_tools("names")
            assert "files__make_dirs" in names and "files__remove" not in names
            assert tools.list_tools("openai", ["time"])[0]["type"] == "function"
            assert tools.call_tool("files__make_dirs", {"path": "via_pyro"})["ok"]
            assert tools.call_tool("files__remove", {"path": "via_pyro"})["code"] == "needs_confirmation"
    finally:
        daemon.shutdown()
        thread.join(timeout=5)
    assert (data_root / "via_pyro").is_dir()


def test_mcp_server_lists_and_calls_tools(data_root):
    mcp = pytest.importorskip("mcp")
    from pegasus.tooling.mcp_server import build_server

    async def go():
        async with mcp.Client(build_server(ToolRouter(["files", "time"], "destructive"))) as client:
            listed = {t.name: t for t in (await client.list_tools()).tools}
            assert listed["files__remove"].annotations.destructive_hint is True
            assert listed["time__now"].annotations.read_only_hint is True
            made = await client.call_tool("files__make_dirs", {"path": "from_mcp"})
            assert not made.is_error
            refused = await client.call_tool("files__remove", {"path": "from_mcp"})
            assert refused.is_error and "needs_confirmation" in refused.content[0].text
            removed = await client.call_tool("files__remove", {"path": "from_mcp", "confirm": True})
            assert not removed.is_error

    asyncio.run(go())
    assert not (data_root / "from_mcp").exists()
