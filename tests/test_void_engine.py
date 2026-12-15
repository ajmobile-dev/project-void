"""Offline broker, ACP and persistence checks. Set VOID_LIVE=1 for a running desk broker."""

import os
import threading
from contextlib import nullcontext
from pathlib import Path

import pytest

from custom_libs import void_engine as v


class Fake:
    def __init__(self, *steps):
        self.steps = iter(steps)
        self.requests = []
        self.closed = 0

    def model_info(self):
        return {"model": "test.gguf", "n_ctx": 8192}

    def tool_stream(self, messages, tools):
        self.requests.append((messages, tools))
        try:
            yield from next(self.steps)
            yield {
                "type": "done",
                "usage": {"input": 10, "output": 3},
                "finish": "stop",
            }
        finally:
            self.closed += 1

    def engine(self):
        e = v.Engine("rules")
        e.connect = lambda: nullcontext(self)
        return e


def call(name, args, idx="one"):
    return {"type": "tool_call", "name": name, "id": idx, "arguments": args}


def test_turn(tmp_path):
    store = v.SqliteStore(tmp_path / "void.db")
    s = store.new(str(tmp_path))
    f = Fake(
        [
            {"type": "thought", "text": "checking"},
            call("list_dir", {}),
            call("write_file", {"path": "x", "content": "no"}, "two"),
        ],
        [{"type": "text", "text": "Done."}],
    )
    e = f.engine()
    assert v.models(e)[0]["modelId"] == "test.gguf"
    events = []
    result = e.run_turn(s, "Hello", events.append, lambda *_: False)
    assert result["text"] == "Done." and result["usage"]["totalTokens"] == 26
    assert not (tmp_path / "x").exists()
    assert f.closed == 2
    messages, tools = f.requests[1]
    assert messages[0] == {"role": "system", "content": "rules"}
    assert tools[0]["function"]["parameters"]["type"] == "object"
    assert [m["role"] for m in messages] == [
        "system",
        "user",
        "assistant",
        "tool",
        "tool",
    ]
    assert (
        messages[-1]["tool_call_id"] == "two" and "Not run" in messages[-1]["content"]
    )
    assert any(u["sessionUpdate"] == "agent_thought_chunk" for u in events)
    store.save(s)
    saved = store.load(s.id)
    assert saved.history == s.history
    cards = v.replay(saved)
    assert [c["status"] for c in cards if c["sessionUpdate"] == "tool_call_update"] == [
        "completed",
        "failed",
    ]
    assert cards[-1]["content"]["text"] == "Done."
    # The desk writes visible entries separately from model state.
    store.db.add_entry(s.id, "user", "Andy", "Hello")
    assert store.list()[0]["sessionId"] == s.id
    store.delete(s.id)
    with pytest.raises(v.EngineError):
        store.load(s.id)


def test_cancel(tmp_path):
    f = Fake(
        [
            {"type": "text", "text": "partial"},
            call("write_file", {"path": "x", "content": "no"}),
        ]
    )
    s = v.Session("test", str(tmp_path))
    events = []
    result = f.engine().run_turn(
        s,
        "go",
        events.append,
        lambda *_: True,
        lambda: any(x["sessionUpdate"] == "agent_message_chunk" for x in events),
    )
    assert result["stopReason"] == "cancelled" and f.closed == 1
    assert s.history[-1] == {"role": "assistant", "content": "partial"}
    assert not (tmp_path / "x").exists()


def test_plan_denies_write(tmp_path):
    s = v.Session("test", str(tmp_path), mode="plan")
    f = Fake(
        [call("write_file", {"path": "x", "content": "no"})],
        [{"type": "text", "text": "Denied"}],
    )
    f.engine().run_turn(
        s, "go", lambda _: None, lambda *_: pytest.fail("unexpected approval")
    )
    assert not (tmp_path / "x").exists()
    assert "plan mode" in s.history[2]["content"]


def test_bad_connection():
    e = v.Engine("local")

    def fail():
        raise OSError("offline")

    e.connect = fail
    with pytest.raises(v.EngineError, match="offline"):
        e.run_turn(v.Session("test", "."), "go", print, lambda *_: False)


@pytest.mark.skipif(
    os.getenv("VOID_LIVE") != "1", reason="needs a running local llama-server"
)
def test_live(broker_module):
    """Use the running llama-server and an isolated broker on a free loopback port."""
    config = broker_module.InitConfig.build(
        str(Path(__file__).resolve().parents[1] / "configs/init.void-desk.json")
    )
    assert config.host == "127.0.0.1"
    config.startup_timeout = 5
    config.request_timeout = 35
    model = config.make_server()
    with v.Pyro5.api.Daemon(host=config.host, port=0) as daemon:
        uri = daemon.register(model, objectId=config.server_name)
        worker = threading.Thread(target=daemon.requestLoop, daemon=True)
        worker.start()
        try:
            check_live(str(uri))
        finally:
            daemon.shutdown()
            worker.join(timeout=3)
            model.close()


def check_live(uri):
    with v.Engine("", uri).connect() as broker:
        info = broker.model_info()
        assert info["model"] and info["n_ctx"] > 0
        stream = broker.tool_stream(
            [{"role": "user", "content": "Say hello in one word."}], [], 128, 0.1
        )
        try:
            events = list(stream)
        finally:
            stream.close()
        assert events[-1]["type"] == "done"
        assert any(e["type"] == "text" for e in events)
        tools = [
            {
                "type": "function",
                "function": {
                    "name": "lookup_colour",
                    "description": "Look up an item colour.",
                    "parameters": {
                        "type": "object",
                        "properties": {"item": {"type": "string"}},
                        "required": ["item"],
                    },
                },
            }
        ]
        messages = [
            {
                "role": "user",
                "content": "Call lookup_colour with item apple. Use the tool, do not guess.",
            }
        ]
        events = list(broker.tool_stream(messages, tools, 128, 0.0))
        calls = [e for e in events if e["type"] == "tool_call"]
        assert calls and calls[0]["name"] == "lookup_colour"
        assert calls[0]["arguments"]["item"].lower() == "apple"
        messages.extend(
            [
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "type": "function",
                            "id": calls[0]["id"],
                            "function": {
                                "name": "lookup_colour",
                                "arguments": '{"item":"apple"}',
                            },
                        }
                    ],
                },
                {"role": "tool", "tool_call_id": calls[0]["id"], "content": "purple"},
            ]
        )
        events = list(broker.tool_stream(messages, tools, 128, 0.0))
        assert (
            "purple"
            in "".join(e["text"] for e in events if e["type"] == "text").lower()
        )


@pytest.fixture
def broker_module(monkeypatch, tmp_path):
    import signal
    import sys

    # This legacy module parses argv and installs signal hooks on import.
    monkeypatch.setattr(sys, "argv", ["broker", "-c", "unused", "-afl", str(tmp_path)])
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    signals = {
        k: signal.getsignal(k) for k in (signal.SIGINT, signal.SIGTERM, signal.SIGQUIT)
    }
    try:
        from custom_libs import gemma4_server
    finally:
        for k, handler in signals.items():
            signal.signal(k, handler)
    return gemma4_server


def test_broker(broker_module):
    m = broker_module
    assert m.InitConfig().host == "0.0.0.0"
    assert m.InitConfig(host="127.0.0.1").host == "127.0.0.1"
    broker = m.Gemma4Server.__new__(m.Gemma4Server)
    broker.budget = m.TokenBudgetConfig(max_n_ctx=1300)
    broker._get_context_bank_block = lambda: ("", 0)
    broker.count_text_tokens = lambda text, add_bos=False: len(text)
    broker.developer_role = "system"
    broker.slot_map = {}
    broker.chat_template_kwargs = {}
    payloads = []
    closed = []

    class Client:
        def props(self):
            return {"model_path": "/models/test.gguf"}

        def chat_stream(self, payload):
            payloads.append(payload)
            try:
                yield {"choices": [{"delta": {"reasoning_content": "plan"}}]}
                yield {"choices": [{"delta": {"content": "ok"}}]}
                for name, args in [("list_", '{"pa'), ("dir", 'th":"."}')]:
                    call = {"index": 0, "function": {"name": name, "arguments": args}}
                    yield {"choices": [{"delta": {"tool_calls": [call]}}]}
                yield {"choices": [{"finish_reason": "tool_calls"}]}
                yield {
                    "choices": [],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 5},
                }
            finally:
                closed.append(True)

    broker.client = Client()
    assert broker.model_info() == {"model": "test.gguf", "n_ctx": 1300}
    messages = [
        {"role": "user", "content": "old" * 200},
        {"role": "assistant", "content": "ok"},
        {"role": "user", "content": "now"},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "a"}]},
        {"role": "tool", "content": "files", "tool_call_id": "a"},
    ]
    events = list(broker.tool_stream(messages, [{"type": "function"}], 100))
    assert payloads[0]["messages"] == messages[-3:]
    assert [x["type"] for x in events] == ["thought", "text", "tool_call", "done"]
    assert events[2] == call("list_dir", {"path": "."}, "call_0")
    assert events[-1]["usage"] == {"input": 3, "output": 5}
    stream = broker.tool_stream(messages, [])
    next(stream)
    stream.close()
    assert len(closed) == 2


def test_pyro_cancel(broker_module):
    """A cancelled remote iterator must release the server-side HTTP stream."""
    closed = threading.Event()

    @v.Pyro5.api.expose
    class Remote:
        def model_info(self):
            return {"model": "local.gguf", "n_ctx": 4096}

        def tool_stream(self, messages, tools):
            try:
                yield {"type": "text", "text": "First"}
                yield {"type": "text", "text": "Late"}
            finally:
                closed.set()

    with v.Pyro5.api.Daemon(host="127.0.0.1", port=0) as daemon:
        uri = daemon.register(Remote())
        worker = threading.Thread(target=daemon.requestLoop, daemon=True)
        worker.start()
        try:
            stop = threading.Event()

            def emit(update):
                if update["sessionUpdate"] == "agent_message_chunk":
                    stop.set()

            result = v.Engine("", str(uri)).run_turn(
                v.Session("s", "."), "hello", emit, lambda *_: False, stop.is_set
            )
            assert result["text"] == "First" and result["stopReason"] == "cancelled"
            assert closed.wait(2)
        finally:
            daemon.shutdown()
            worker.join(timeout=3)


def test_agent_refuses_side_effects(tmp_path, monkeypatch):
    import asyncio
    import runpy
    import sys

    monkeypatch.setattr(sys, "path", sys.path.copy())
    agent = runpy.run_path(str(Path(__file__).resolve().parents[1] / "bin/void_agent"))
    store = v.SqliteStore(tmp_path / "agent.db")
    monkeypatch.setitem(
        agent["Conversations"].__init__.__globals__, "SqliteStore", lambda: store
    )
    target = tmp_path / "denied"
    f = Fake(
        [call("write_file", {"path": str(target), "content": "blocked"})],
        [{"type": "text", "text": "Refused"}],
    )
    convs = agent["Conversations"](tmp_path, f.engine())
    handle = agent["make_handler"](convs)
    msg = {
        "sender": "test",
        "conversation_id": "abc",
        "message_id": "note",
        "kind": "message",
        "payload": {"text": "remember"},
        "reply_required": False,
    }
    assert asyncio.run(handle(msg)) is None
    result = asyncio.run(
        handle({**msg, "message_id": "request", "reply_required": True})
    )
    assert result == {"answer": "Refused", "model": "test.gguf"}
    assert not target.exists()
    saved = store.load(convs.ids["abc"])
    assert "remember" in saved.history[0]["content"]
    assert saved.history[2]["content"].startswith("Not run:")
