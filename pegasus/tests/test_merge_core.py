"""Core framework added in the Gideon + Beck merge (Luther, 2026-11-27). Needs only pytest (Pyro5 for daemon tests)."""

from __future__ import annotations

import json
import logging
import threading
import time

import pytest

from pegasus.common import config, error, error_code, preflight
from pegasus.common.jobs import JobRunner
from pegasus.common.manifest import load_manifest, reserved_ports, service_entry, services_for_node
from pegasus.common.schema import method_schema, type_schema, validate
from pegasus.launcher.serve import SERVICES, load_class


# ---- configuration --------------------------------------------------------------------------------
def test_env_prefers_pegasus_then_beck(monkeypatch):
    monkeypatch.setenv("BECK_DATA_ROOT", "/b")
    assert config.env("DATA_ROOT") == "/b"
    monkeypatch.setenv("PEGASUS_DATA_ROOT", "/p")
    assert config.env("DATA_ROOT") == "/p"
    monkeypatch.setenv("PEGASUS_DATA_ROOT", "")
    assert config.env("DATA_ROOT") == "/b"  # empty counts as unset
    assert config.env("NOPE", "d") == "d" and config.env_int("NOPE", 7) == 7
    monkeypatch.setenv("PEGASUS_FLAG", "yes")
    assert config.env_bool("FLAG") is True


def test_cluster_env_is_optional_and_never_overrides(tmp_path, monkeypatch):
    assert config.load_cluster_env((str(tmp_path / "missing.env"),)) == {}
    f = tmp_path / "cluster.env"
    f.write_text('# comment\nexport PEGASUS_X_NEW="1"\nPEGASUS_X_SET=from_file\nnot a line\n')
    monkeypatch.setenv("PEGASUS_X_SET", "from_env")
    monkeypatch.delenv("PEGASUS_X_NEW", raising=False)
    added = config.load_cluster_env((str(f),))
    assert added == {"PEGASUS_X_NEW": "1"}
    import os

    assert os.environ["PEGASUS_X_SET"] == "from_env"
    monkeypatch.delenv("PEGASUS_X_NEW")


def test_data_root_accepts_both_names(tmp_path, monkeypatch):
    from pegasus.common import paths

    monkeypatch.setenv("PEGASUS_DATA_ROOT", str(tmp_path / "p"))
    assert paths.data_root() == (tmp_path / "p").resolve()
    monkeypatch.setenv("PEGASUS_ALLOWED_DIRS", str(tmp_path / "extra"))
    (tmp_path / "extra").mkdir()
    assert paths.resolve(tmp_path / "extra" / "f") == (tmp_path / "extra" / "f").resolve()
    with pytest.raises(PermissionError):
        paths.resolve("/etc/passwd")


# ---- errors and schemas ---------------------------------------------------------------------------
def test_error_codes_round_trip():
    exc = error("needs_gpu", "no CUDA")
    assert isinstance(exc, RuntimeError) and str(exc) == "[needs_gpu] no CUDA"
    assert error_code(exc) == "needs_gpu" and error_code("plain") is None
    assert isinstance(error("path_not_allowed", "x"), PermissionError)


def test_type_schemas():
    from typing import Literal

    assert type_schema(int) == {"type": "integer"}
    assert type_schema(list[str]) == {"type": "array", "items": {"type": "string"}}
    assert type_schema(str | None) == {"type": ["string", "null"]}
    assert type_schema(dict[str, float]) == {"type": "object", "additionalProperties": {"type": "number"}}
    assert type_schema(Literal["a", "b"]) == {"enum": ["a", "b"], "type": "string"}
    assert type_schema(list[str] | str) == {"anyOf": [{"type": "array", "items": {"type": "string"}},
                                                      {"type": "string"}]}


def test_method_schema_and_validation():
    def f(self, path: str, n: int = 3, tags: list[str] | None = None, _private=None, **kw) -> dict:
        """Do a thing.

        More text."""

    schema = method_schema(f)
    assert schema["required"] == ["path"] and set(schema["properties"]) == {"path", "n", "tags"}
    assert schema["properties"]["n"] == {"type": "integer", "default": 3}
    assert validate({"path": "x"}, schema) == []
    problems = validate({"n": "3", "zzz": 1}, schema)
    assert any("missing required" in p for p in problems) and any("unknown argument" in p for p in problems)
    assert any("'n' should be" in p for p in problems)
    assert validate({"path": "x", "n": True}, schema)  # bool is not an integer here


@pytest.mark.parametrize("name", sorted(SERVICES))
def test_describe_has_schemas_and_tiers(name):
    desc = load_class(SERVICES[name])().describe()
    json.dumps(desc)
    assert desc["tier"] in ("broker", "gpu", "media")
    for meta in desc["methods"].values():
        assert meta["parameters"]["type"] == "object"


def test_health_reports_missing_dependencies():
    from pegasus.common import BeckService

    class Needy(BeckService):
        requirements = ("json", "surely_not_installed_pkg")

    h = Needy().health()
    assert h["ready"] is False and h["missing_dependencies"] == ["surely_not_installed_pkg"]


# ---- manifest -------------------------------------------------------------------------------------
def test_manifest_covers_every_service_with_unique_ports():
    m = load_manifest()
    keys = [e["key"] for e in m["services"]]
    assert sorted(keys) == sorted(SERVICES)
    ports = [e["port"] for e in m["services"]]
    assert len(ports) == len(set(ports))
    assert not set(ports) & set(reserved_ports())
    assert 9110 in reserved_ports() and 9090 in reserved_ports()
    for e in m["services"]:
        assert e["object_id"] == load_class(SERVICES[e["key"]]).object_id
        assert set(e["nodes"]) <= set(m["nodes"])


def test_manifest_keeps_gideons_ports():
    expected = {"system": 9101, "rag": 9102, "inference": 9103, "web": 9104, "datasets": 9105, "pretraining": 9106,
                "spot_finetune": 9107, "tokenizer": 9108, "model_factory": 9109, "speech_in": 9111,
                "speech_out": 9112, "video": 9115}
    assert {k: service_entry(k)["port"] for k in expected} == expected
    assert "spot_finetune" in services_for_node("void-0") and "speech_out" in services_for_node("void-media")


# ---- preflight ------------------------------------------------------------------------------------
def test_preflight_estimates_and_reports():
    assert preflight.estimate_gb(1_000_000_000, "inference_bf16") == pytest.approx(2.235, abs=0.01)
    with pytest.raises(ValueError):
        preflight.estimate_gb(1, "nonsense")
    report = preflight.check(need_cuda=False, ram_gb=0.001)
    assert report["ok"] and isinstance(report["gpus"], list)
    if not preflight.gpu_inventory():
        bad = preflight.check(need_cuda=True)
        assert not bad["ok"] and bad["problems"][0]["code"] == "needs_gpu"
        with pytest.raises(RuntimeError, match=r"\[needs_gpu\]"):
            preflight.require(need_cuda=True)
        huge = preflight.check(ram_gb=10_000_000)
        assert huge["problems"][0]["code"] == "insufficient_ram"


def test_preflight_can_be_skipped(monkeypatch):
    monkeypatch.setenv("PEGASUS_SKIP_PREFLIGHT", "1")
    assert preflight.require(need_cuda=True, vram_gb=1e9) == {"ok": True, "skipped": True}


# ---- jobs -----------------------------------------------------------------------------------------
def test_job_progress_and_cancel():
    runner = JobRunner()
    gate = threading.Event()

    def work(report):
        for step in range(1000):
            if report(step=step):
                return {"stopped_at": step}
            gate.wait(0.01)
        return {"stopped_at": None}

    job = runner.start("demo", work, with_progress=True)
    time.sleep(0.1)
    assert runner.status(job["job_id"])["progress"]["step"] >= 0
    runner.cancel(job["job_id"])
    final = runner.wait(job["job_id"], timeout=5)
    assert final["status"] == "cancelled" and final["result"]["stopped_at"] is not None
    with pytest.raises(KeyError):
        runner.cancel("nope")


# ---- launcher -------------------------------------------------------------------------------------
def test_launcher_list_shows_ports(capsys):
    from pegasus.launcher.serve import main

    assert main(["--list"]) == 0
    out = capsys.readouterr().out
    assert "spot_finetune" in out and "9107" in out and "gpu" in out


def test_launcher_warns_when_exposed(caplog):
    from pegasus.launcher.serve import warn_if_exposed

    with caplog.at_level(logging.WARNING, logger="pegasus.serve"):
        warn_if_exposed("127.0.0.1", 5440)
        assert not caplog.records
        warn_if_exposed("0.0.0.0", 5440)
    assert "NO authentication" in caplog.text


def test_cluster_mode_daemon_round_trip():
    pyro_api = pytest.importorskip("Pyro5.api")
    from pegasus.launcher.serve import build_daemon

    daemon, uris = build_daemon(["datasets"], "127.0.0.1", 0, legacy_ids=True)
    thread = threading.Thread(target=daemon.requestLoop, daemon=True)
    thread.start()
    try:
        assert set(uris) == {"pegasus.datasets", "dataset_server", "dataset-server"}
        with pyro_api.Proxy(uris["dataset_server"]) as legacy, pyro_api.Proxy(uris["pegasus.datasets"]) as new:
            assert legacy.health()["object_id"] == "pegasus.datasets"
            assert legacy.health()["uptime_s"] <= new.health()["uptime_s"] + 1  # same shared instance
    finally:
        daemon.shutdown()
        thread.join(timeout=5)
