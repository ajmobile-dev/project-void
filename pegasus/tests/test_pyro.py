"""Pyro5 round trips: every service registers, describes itself and returns serpent-safe data."""

import json
import threading

import pytest

pyro_api = pytest.importorskip("Pyro5.api")

from pegasus.launcher.serve import SERVICES, build_daemon, load_class  # noqa: E402


@pytest.mark.parametrize("name", sorted(SERVICES))
def test_every_service_describes_itself(name):
    cls = load_class(SERVICES[name])
    desc = cls().describe()
    json.dumps(desc)  # must be JSON serializable
    assert desc["object_id"] == cls.object_id and desc["methods"], name
    assert {"health", "describe"} <= set(desc["methods"])


def test_object_ids_are_unique():
    ids = [load_class(spec).object_id for spec in SERVICES.values()]
    assert len(ids) == len(set(ids))


@pytest.fixture
def daemon_uri():
    daemon, uris = build_daemon(["files", "system", "sql_batch", "datasets", "tokenizer"], "127.0.0.1", 0,
                                legacy_ids=True)
    thread = threading.Thread(target=daemon.requestLoop, daemon=True)
    thread.start()
    yield uris
    daemon.shutdown()
    thread.join(timeout=5)


def test_round_trip_over_pyro(daemon_uri, data_root):
    with pyro_api.Proxy(daemon_uri["pegasus.system"]) as system:
        assert system.health()["service"] == "SystemUtils"
    with pyro_api.Proxy(daemon_uri["pegasus.files"]) as files:
        # bytes travel as serpent's base64 dict and are unwrapped on the server
        assert files.write_bytes("x/blob.bin", b"\x00\x01\x02")["bytes"] == 3
        assert (data_root / "x" / "blob.bin").read_bytes() == b"\x00\x01\x02"
        with pytest.raises(PermissionError):
            files.read_text("/etc/hostname")
    with pyro_api.Proxy(daemon_uri["pegasus.sql_batch"]) as sql:
        assert sql.preview("a", "b", 10, 4)["batches"] == 3
    with pyro_api.Proxy(daemon_uri["dataset_server"]) as legacy:
        assert "fineweb-edu" in legacy.catalog()
    assert "standalone-tokenizer" in daemon_uri
