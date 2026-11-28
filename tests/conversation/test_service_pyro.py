"""ConversationService over a real in-process Pyro5 daemon (design T1 over Pyro5; contract §3.7 error codes)."""

import threading

import pytest
import Pyro5.api
from conftest import FakeGateway

from conversation.model import SessionConfig
from conversation.registry import SessionRegistry
from conversation.service import ConversationService
from conversation.store import InMemoryConversationStore


@pytest.fixture
def remote():
    gateway = FakeGateway()
    registry = SessionRegistry(InMemoryConversationStore(), gateway,
                               lambda p, c: SessionConfig(instructions="test persona", assistant_name="Void"))
    daemon = Pyro5.api.Daemon(host="127.0.0.1", port=0)
    uri = daemon.register(ConversationService(registry), objectId="conversation")
    th = threading.Thread(target=daemon.requestLoop, daemon=True)
    th.start()
    yield uri, gateway
    daemon.shutdown()


def test_text_turn_streams_over_pyro(remote):
    uri, gateway = remote
    with Pyro5.api.Proxy(uri) as p:
        sid = p.open_session("void", "pytest")["session_id"]
        events = list(p.submit_text(sid, "hello", "Andy", {"emit_tokens": True}))
        assert events[0]["type"] == "turn_started" and events[-1]["type"] == "turn_committed"
        assert [e["text"] for e in events if e["type"] == "sentence"] == ["Hello there.", "How are you today?"]
        hist = p.get_history(sid)
        assert [h["kind"] for h in hist] == ["UTTERANCE", "REPLY"]
        assert p.open_session("void", "pytest") == {"session_id": sid, "resumed": True, "last_seq": 2}


def test_bytes_and_events_over_pyro(remote):
    import io
    from PIL import Image
    uri, gateway = remote
    buf = io.BytesIO()
    Image.new("RGB", (16, 16), "red").save(buf, format="JPEG")
    with Pyro5.api.Proxy(uri) as p:
        sid = p.open_session("void", "pytest2")["session_id"]
        out = p.submit_video(sid, buf.getvalue() * 2, {"present": ["Andy"]})       # serpent wraps the bytes
        assert out["dropped"] is False and out["entry"]["meta"]["frames"] == 2
        ev = p.add_event(sid, "NOTICE", "SYSTEM", "system", "The front door opened.")
        assert ev["entry"]["seq"] == 2
        assert p.set_facts(sid, ["The office is upstairs."])["entry"]["kind"] == "NOTICE"


def test_errors_arrive_as_runtime_errors_with_codes(remote):
    uri, _ = remote
    with Pyro5.api.Proxy(uri) as p:
        with pytest.raises(RuntimeError) as ei:
            p.get_history("0123456789abcdef")
        assert str(ei.value).startswith("[SessionNotFound]")
        sid = p.open_session("void", "pytest3")["session_id"]
        with pytest.raises(RuntimeError) as ei:
            p.add_event(sid, "NOT_A_KIND", "SYSTEM", "x", "y")
        assert str(ei.value).startswith("[InvalidArgument]")
        with pytest.raises(RuntimeError) as ei:
            p.interrupt(sid, "no-such-turn", "")
        assert str(ei.value).startswith("[TurnNotFound]")
        p.close_session(sid)
        with pytest.raises(RuntimeError) as ei:
            p.get_session_status(sid)
        assert str(ei.value).startswith("[SessionClosed]")
