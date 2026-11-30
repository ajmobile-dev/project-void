"""Condensing stops when its turn ends (found live 2026-11-30: an abandoned message kept the only model slot)."""

import threading
import time

import pytest
import Pyro5.api
from conftest import FakeGateway, drain
from test_condense import ShrinkingGateway, make, paragraph

from conversation.model import ConversationError, SessionConfig
from conversation.registry import SessionRegistry
from conversation.service import ConversationService
from conversation.store import InMemoryConversationStore, JsonlConversationStore

BIG = "\n\n".join(paragraph(i) for i in range(60))


class SlowHandle:
    """One rewrite: a word every 20 ms until it is done or cancelled."""

    def __init__(self, g, text):
        self.g, self.text, self.cancelled = g, text, threading.Event()

    def cancel(self):
        self.cancelled.set()

    def __iter__(self):
        for w in self.text.split(" "):
            if self.cancelled.wait(0.02):
                self.g.stopped += 1
                return
            self.g.last_work = time.time()
            yield "token", w + " "


class SlowGateway(ShrinkingGateway):
    def __init__(self, **kw):
        super().__init__(n_ctx=2000, **kw)
        self.stopped, self.last_work, self.started = 0, 0.0, threading.Event()

    def open_completion(self, messages, max_new_tokens, slot_key, sampling, timeout=120.0):
        text = super().complete(messages, max_new_tokens, slot_key, sampling, timeout)
        self.started.set()
        return SlowHandle(self, text + " x" * 20)


def in_background(it):
    events, th = [], None

    def run():
        for e in it:
            events.append(e)
    th = threading.Thread(target=run, daemon=True)
    th.start()
    return events, th


def assert_idle(g, within=1.0):
    time.sleep(within)
    quiet_since = g.last_work
    calls = len(g.condense_calls)
    time.sleep(0.5)
    assert g.last_work == quiet_since and len(g.condense_calls) == calls, "condensing is still running"


def wait_turn(s):
    for _ in range(200):
        if s.status()["inflight_turns"]:
            return s.status()["inflight_turns"][0]
        time.sleep(0.01)
    pytest.fail("no turn to interrupt while condensing")


def test_the_turn_is_announced_before_condensing_starts():
    g = SlowGateway()
    events = make(g).submit_text(BIG, "Andy")
    assert next(events)["type"] == "turn_started" and g.condense_calls == []
    events.close()


def test_interrupt_stops_condensing_at_once_and_frees_the_lane():
    g = SlowGateway()
    s = make(g)
    events, th = in_background(s.submit_text(BIG, "Andy"))
    tid = wait_turn(s)
    assert g.started.wait(5)
    t = time.time()
    assert s.interrupt(tid, "").status.value == "INTERRUPTED"
    th.join(2)
    assert not th.is_alive() and time.time() - t < 1.5 and g.stopped == 1
    assert events[-1]["type"] == "turn_committed" and events[-1]["status"] == "INTERRUPTED"
    assert_idle(g, 0.1)
    assert drain(s.submit_text("hello", "Andy"))[-1]["status"] == "COMMITTED"


def test_an_interrupted_big_message_does_not_fill_the_next_prompt():
    g = SlowGateway()
    s = make(g)
    _, th = in_background(s.submit_text(BIG, "Andy"))
    tid = wait_turn(s)
    g.started.wait(5)
    s.interrupt(tid, "")
    th.join(2)
    drain(s.submit_text("hello", "Andy"))
    assert sum(len(str(m["content"])) for m in g.last()["messages"]) < len(BIG) / 4
    assert [e for e in s.history() if e["kind"] == "UTTERANCE"][0]["text"] == BIG      # the timeline keeps it all


def test_closing_the_session_stops_condensing():
    g = SlowGateway()
    s = make(g)
    _, th = in_background(s.submit_text(BIG, "Andy"))
    wait_turn(s)
    g.started.wait(5)
    s.close()
    th.join(2)
    assert not th.is_alive()
    assert_idle(g, 0.1)


def test_closing_the_session_stops_a_tool_request():
    g = SlowGateway()
    s = make(g)
    err = []

    def run():
        try:
            s.submit_tool_request(BIG, "Andy")
        except ConversationError as e:
            err.append(e.code)
    th = threading.Thread(target=run, daemon=True)
    th.start()
    assert g.started.wait(5)
    s.close()
    th.join(2)
    assert not th.is_alive() and err
    assert_idle(g, 0.1)


def test_interrupt_stops_persona_condensing_and_nothing_partial_is_cached():
    g = SlowGateway()
    s = make(g, instructions="\n\n".join(paragraph(i) for i in range(30)))
    _, th = in_background(s.submit_text("hi", "Andy"))
    tid = wait_turn(s)
    assert g.started.wait(5)
    s.interrupt(tid, "")
    th.join(2)
    assert not th.is_alive() and s._persona_cache == ("", "")
    assert_idle(g, 0.1)


def test_the_condensed_text_survives_a_restart(tmp_path):
    from conversation.model import SessionRecord
    from conversation.session import ConversationSession
    store = JsonlConversationStore(str(tmp_path))
    rec = SessionRecord("a" * 32, "default", "t", SessionConfig())
    store.create_session(rec)
    drain(ConversationSession(rec, store, ShrinkingGateway(n_ctx=2000)).submit_text("\n\n".join(paragraph(i) for i in range(20)), "Andy"))
    utt = [e for e in JsonlConversationStore(str(tmp_path)).load_entries("a" * 32) if e.kind.value == "UTTERANCE"][0]
    assert utt.meta["prompt_text"] and utt.meta["condensed"]["to_tokens"] < utt.meta["condensed"]["from_tokens"]


@pytest.mark.parametrize("method", ["submit_text", "submit_tool_request"])
def test_a_client_that_disappears_stops_condensing(method):
    g = SlowGateway()
    registry = SessionRegistry(InMemoryConversationStore(), g, lambda p, c: SessionConfig(instructions="p"))
    from conversation.service import client_gone
    registry.client_gone = client_gone
    daemon = Pyro5.api.Daemon(host="127.0.0.1", port=0)
    uri = daemon.register(ConversationService(registry), objectId="conversation")
    threading.Thread(target=daemon.requestLoop, daemon=True).start()
    with Pyro5.api.Proxy(uri) as p:
        sid = p.open_session("void", "pytest")["session_id"]
    import subprocess, sys
    code = (f"import Pyro5.api; p = Pyro5.api.Proxy({str(uri)!r}); r = p.{method}({sid!r}, open(0).read()); list(r)")
    proc = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, text=True)
    proc.stdin.write(BIG)
    proc.stdin.close()
    assert g.started.wait(15)
    proc.kill()
    proc.wait()
    assert_idle(g, 1.5)
    s = registry.get(sid)
    assert s.status()["speaking"] is None
    daemon.shutdown()


def test_a_connected_client_is_not_mistaken_for_a_gone_one():
    g = SlowGateway()
    from conversation.service import client_gone
    registry = SessionRegistry(InMemoryConversationStore(), g, lambda p, c: SessionConfig(instructions="p"))
    registry.client_gone = client_gone
    daemon = Pyro5.api.Daemon(host="127.0.0.1", port=0)
    uri = daemon.register(ConversationService(registry), objectId="conversation")
    threading.Thread(target=daemon.requestLoop, daemon=True).start()
    with Pyro5.api.Proxy(uri) as p:
        sid = p.open_session("void", "pytest")["session_id"]
        assert list(p.submit_text(sid, "\n\n".join(paragraph(i) for i in range(20)), "Andy"))[-1]["status"] == "COMMITTED"
    daemon.shutdown()
