"""bin/void-server.start: the instance file, and forwarding to a real Pyro5 daemon."""

import importlib.util
import json
import os
import socket
import subprocess
import sys
import threading
import time
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest
import Pyro5.api

SCRIPT = Path(__file__).resolve().parents[2] / "bin/void-server.start"


def load():
    sys.dont_write_bytecode = True
    loader = SourceFileLoader("void_server_start", str(SCRIPT))
    m = importlib.util.module_from_spec(importlib.util.spec_from_loader("void_server_start", loader))
    loader.exec_module(m)
    return m


vs = load()


@pytest.mark.parametrize("text", ["PYRO:void@r-mbp:3180", "PYRO:void@r-mbp:3180\n", "\n  PYRO:void@r-mbp:3180  \r\n\n"])
def test_good_line(text):
    assert vs.parse_instance(text) == ("r-mbp", 3180)


@pytest.mark.parametrize("text", ["", "\n", "r-mbp:3180", "http://r-mbp:8080", "PYRO:void@r-mbp", "PYRO:void@r-mbp:0",
                                  "PYRO:void@r-mbp:99999", "PYRO:conversation@r-mbp:3180",
                                  "PYRO:void@a:1\nPYRO:void@b:2", "PYRO:void@r-mbp:3180 extra"])
def test_bad_lines_are_refused(text):
    with pytest.raises(vs.InstanceError):
        vs.parse_instance(text)


@Pyro5.api.expose
class Void:
    def __init__(self):
        self.gone = threading.Event()

    def echo(self, x):
        return x

    def stream(self, n):
        for i in range(n):
            yield f"s{i}"

    def wait_for_close(self):
        self.gone.clear()
        return True


class WatchingDaemon(Pyro5.api.Daemon):
    closed = None

    def clientDisconnect(self, conn):
        if self.closed is not None:
            self.closed.set()


@pytest.fixture()
def chain():
    daemon = WatchingDaemon(host="127.0.0.1", port=0)
    daemon.closed = threading.Event()
    void, conversation = Void(), Void()
    daemon.register(void, objectId="void")
    daemon.register(conversation, objectId="conversation")
    threading.Thread(target=daemon.requestLoop, daemon=True).start()
    listener = socket.create_server(("127.0.0.1", 0))
    target = ("127.0.0.1", daemon.sock.getsockname()[1])
    threading.Thread(target=vs.relay, args=(listener, target), daemon=True).start()
    yield daemon, listener.getsockname()[1]
    listener.close()
    daemon.shutdown()


@pytest.mark.parametrize("serializer", ["serpent", "marshal"])
@pytest.mark.parametrize("name", ["void", "conversation"])
def test_calls_and_streams_pass_through(chain, name, serializer):
    with Pyro5.api.Proxy(f"PYRO:{name}@127.0.0.1:{chain[1]}") as p:
        p._pyroSerializer = serializer
        big = "x" * 3_000_000
        assert p.echo(big) == big
        assert list(p.stream(50)) == [f"s{i}" for i in range(50)]


def test_many_clients_at_once(chain):
    results = []

    def one(i):
        with Pyro5.api.Proxy(f"PYRO:void@127.0.0.1:{chain[1]}") as p:
            results.append(p.echo(i) == i and len(list(p.stream(20))) == 20)
    threads = [threading.Thread(target=one, args=(i,)) for i in range(16)]
    [t.start() for t in threads]
    [t.join(10) for t in threads]
    assert results == [True] * 16


def test_a_client_that_leaves_is_noticed_by_the_server(chain):
    daemon, port = chain
    p = Pyro5.api.Proxy(f"PYRO:void@127.0.0.1:{port}")
    assert p.echo(1) == 1
    daemon.closed.clear()
    p._pyroRelease()
    assert daemon.closed.wait(3)            # condensing and replies stop when the client goes away


def test_a_server_that_leaves_is_noticed_by_the_client():
    server = socket.create_server(("127.0.0.1", 0))
    listener = socket.create_server(("127.0.0.1", 0))
    threading.Thread(target=vs.relay, args=(listener, server.getsockname()), daemon=True).start()
    c = socket.create_connection(listener.getsockname(), timeout=5)
    s, _ = server.accept()
    s.close()
    assert c.recv(1) == b""
    c.close(), listener.close(), server.close()


def test_unreachable_server_is_an_error_at_once():
    with socket.create_server(("127.0.0.1", 0)) as s:
        dead = s.getsockname()
    listener = socket.create_server(("127.0.0.1", 0))
    threading.Thread(target=vs.relay, args=(listener, dead), daemon=True).start()
    start = time.time()
    with pytest.raises(Pyro5.errors.CommunicationError):
        with Pyro5.api.Proxy(f"PYRO:void@127.0.0.1:{listener.getsockname()[1]}") as p:
            p.echo(1)
    assert time.time() - start < 3
    listener.close()


def run(tmp_path, instance, port=3180):
    cfg = tmp_path / "init.json"
    cfg.write_text(json.dumps({"port": port, "server_name": "void"}))
    f = tmp_path / "current-void-server.instance"
    if instance is not None:
        f.write_text(instance)
    env = {**os.environ, "VOID_INSTANCE_FILE": str(f), "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.Popen([sys.executable, str(SCRIPT), "-c", str(cfg)], env=env, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


@pytest.mark.parametrize("bad", ["http://r-mbp:8080", "PYRO:void@127.0.0.1:3180", "PYRO:void@localhost:3180"])
def test_bad_file_or_itself_stops_the_service(tmp_path, bad):
    p = run(tmp_path, bad)
    out, _ = p.communicate(timeout=15)
    assert p.returncode == 1 and "[void]" in out


def test_the_real_script_forwards_on_the_config_port(tmp_path, chain):
    with socket.create_server(("127.0.0.1", 0)) as s:
        port = s.getsockname()[1]
    p = run(tmp_path, f"PYRO:void@127.0.0.1:{chain[1]}\n", port)
    try:
        assert f"port {port} ->" in p.stdout.readline()
        with Pyro5.api.Proxy(f"PYRO:void@127.0.0.1:{port}") as proxy:
            assert proxy.echo("hi") == "hi"
    finally:
        p.kill()
        p.wait()


def test_without_the_file_the_local_broker_gets_the_same_arguments(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(vs, "INSTANCE_FILE", tmp_path / "missing")
    monkeypatch.setattr(vs.os, "execv", lambda exe, argv: seen.append(argv) or sys.exit(0))
    with pytest.raises(SystemExit):
        vs.main(["-c", "x.json", "-d"])
    assert seen[0][1].endswith("bin/gemma-server.start") and seen[0][2:] == ["-c", "x.json", "-d"]
