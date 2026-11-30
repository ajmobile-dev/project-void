"""Empty replies (asked for once more, and explained) and questions about an image that is still being described."""

import threading
import time
from types import SimpleNamespace

import pytest
from conftest import FakeGateway, FakeStream, text_of

from conversation.gateway import _GemmaStream
from conversation.model import SessionConfig
from conversation.registry import SessionRegistry
from conversation.store import InMemoryConversationStore

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20


class Scripted(FakeGateway):
    """One reply per request; an Exception is raised instead."""

    def __init__(self, *replies, **kw):
        super().__init__(**kw)
        self.replies = list(replies)

    def stream(self, messages, *a, **kw):
        self._record("stream", messages, 0, "chat", {})
        s = FakeStream(self.replies.pop(0), 0, "ok")
        s.finish_reason, s.reasoning = "stop", "hmm"
        return s


def open_session(gw, **cfg):
    s, _ = SessionRegistry(InMemoryConversationStore(), gw, lambda p, c: SessionConfig(user_name="Andy", **cfg)).open("default", "pc")
    return s


def prompt(gw):
    return "\n".join(text_of(m) for m in gw.last()["messages"])


# ---------------------------------------------------------------- empty replies
@pytest.mark.parametrize("nothing", ["", "[interrupted]", "[now 2026-11-30 04:45"])
def test_an_empty_reply_is_asked_for_once_more_and_explained(nothing):
    gw = Scripted(nothing, "Hello there.")
    s = open_session(gw)
    ev = list(s.submit_text("hi", "Andy"))
    assert [e["text"] for e in ev if e["type"] == "sentence"] == ["Hello there."]
    reply = s._entries[-1]
    assert reply.text == "Hello there." and reply.meta["finish_reason"] == "stop"
    assert reply.meta["empty_attempts"] == [{"finish_reason": "stop", "raw": nothing, "reasoning": "hmm"}]
    assert len([e for e in ev if e["type"] == "turn_committed"]) == 1


def test_twice_empty_ends_there():
    gw = Scripted("", "", "never asked for")
    s = open_session(gw)
    ev = list(s.submit_text("hi", "Andy"))
    assert ev[-1]["type"] == "turn_committed" and s._entries[-1].text == ""
    assert len(s._entries[-1].meta["empty_attempts"]) == 2 and len(gw.requests) == 2


def test_a_normal_reply_is_asked_for_once_and_silence_is_fine_when_nobody_asked():
    gw = Scripted("Hello.", "")
    s = open_session(gw)
    list(s.submit_text("hi", "Andy"))
    assert "empty_attempts" not in s._entries[-1].meta
    list(s.submit_text("", "Andy", {"modality": "proactive"}))
    assert len(gw.requests) == 2


def test_the_gateway_reads_why_the_model_stopped():
    lines = [b'data: {"choices":[{"delta":{"reasoning_content":"let me see"}}]}', b'data: {"choices":[{"delta":{"content":"Hi."}}]}',
             b'data: {"choices":[{"delta":{},"finish_reason":"length"}]}', b"data: [DONE]"]
    resp = SimpleNamespace(status_code=200, iter_lines=lambda: iter(lines), close=lambda: None)
    client = SimpleNamespace(session=SimpleNamespace(post=lambda *a, **k: resp), _url=lambda p: p)
    h = _GemmaStream(SimpleNamespace(server=SimpleNamespace(client=client)), {}, 18, 5)
    assert list(h._deltas()) == ["Hi."] and h.finish_reason == "length" and h.reasoning == "let me see"


# ---------------------------------------------------------------- images
def looking(s, gw, seconds):
    gw.vision_delay = seconds
    t = threading.Thread(target=s.submit_image, args=(PNG, "", "Andy"))
    t.start()
    end = time.monotonic() + 2
    while not s._looking and time.monotonic() < end:
        time.sleep(0.005)
    assert s._looking
    return t


def test_a_question_waits_for_the_image_being_described():
    gw = FakeGateway(vision_reply="A red bicycle.")
    s = open_session(gw)
    t = looking(s, gw, 0.4)
    ev = list(s.submit_text("what is in it?", "Andy"))
    t.join()
    assert ev[0]["type"] == "turn_started" and ev[-1]["type"] == "turn_committed"
    assert "A red bicycle." in prompt(gw) and "not seen it yet" not in prompt(gw)
    reply = next(e for e in s._entries if e.kind.value == "REPLY")
    seen = next(e for e in s._entries if e.kind.value == "PERCEPTION")
    assert reply.context_upto_seq == reply.meta["context_upto_seq"] >= seen.seq


def test_the_wait_is_bounded_and_the_model_is_told():
    gw = FakeGateway()
    s = open_session(gw, image_wait_s=0.1)
    t = looking(s, gw, 1.0)
    began = time.monotonic()
    list(s.submit_text("what is in it?", "Andy"))
    assert time.monotonic() - began < 0.7
    assert "Andy shared an image." in prompt(gw) and "not seen it yet" in prompt(gw)
    t.join()


def test_interrupting_ends_the_wait():
    gw = FakeGateway()
    s = open_session(gw, image_wait_s=5)
    t = looking(s, gw, 1.5)
    events = s.submit_text("what is in it?", "Andy")
    turn = next(events)["turn_id"]
    threading.Timer(0.1, s.interrupt, (turn, "")).start()
    began = time.monotonic()
    ev = list(events)
    assert time.monotonic() - began < 1 and ev[-1]["status"] == "INTERRUPTED"
    assert not [r for r in gw.requests if r["kind"] == "stream"]
    t.join()


def test_the_camera_never_delays_a_reply():
    gw = FakeGateway(vision_delay=1.0)
    s = open_session(gw)
    t = threading.Thread(target=s._perceive, args=(["[camera]"], [], None, {}, lambda text: None))
    t.start()
    time.sleep(0.1)
    began = time.monotonic()
    list(s.submit_text("hi", "Andy"))
    assert time.monotonic() - began < 0.5 and "image" not in prompt(gw)
    t.join()


@pytest.mark.parametrize("failure", ["empty", "error"])
def test_an_image_that_could_not_be_looked_at_is_said(failure, monkeypatch):
    gw = FakeGateway(vision_reply="")
    s = open_session(gw)
    if failure == "error":
        def broken(*a, **k):
            raise RuntimeError("[InferenceFailed] no")
        monkeypatch.setattr(gw, "complete", broken)
    with pytest.raises(RuntimeError):
        s.submit_image(PNG, "", "Andy")
    list(s.submit_text("what is in it?", "Andy"))
    assert "could not be looked at" in prompt(gw) and not s._looking


def test_something_that_is_not_an_image_leaves_no_trace():
    s = open_session(FakeGateway())
    with pytest.raises(Exception):
        s.submit_image(b"not an image", "", "Andy")
    assert s._entries == []
