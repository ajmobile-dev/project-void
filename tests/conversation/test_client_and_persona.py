"""Frame budget, persona/trait sync, no-change filter, and ConversationClient over Pyro5 (serpent and marshal)."""

import copy
import io
import json
import threading
import time

import pytest
import Pyro5.api
from conftest import FakeGateway, drain, text_of
from PIL import Image

from conversation.client import ConversationClient, conversation_uri
from conversation.model import SessionConfig, SessionRecord
from conversation.registry import SessionRegistry
from conversation.service import ConversationService
from conversation.session import ConversationSession
from conversation.store import InMemoryConversationStore, JsonlConversationStore

PERSONA = {"instructions": ["Be brief."], "personality": {"adopt": {"traits": {"openness": 100, "aggression": 39}}}}


def mjpeg(n):
    out = b""
    for i in range(n):
        b = io.BytesIO()
        Image.new("RGB", (16, 16), (i, 0, 0)).save(b, "JPEG")
        out += b.getvalue()
    return out


def session(g, **cfg):
    store = InMemoryConversationStore()
    rec = SessionRecord("s1", "default", "t", SessionConfig(**cfg))
    store.create_session(rec)
    return ConversationSession(rec, store, g)


# ------------------------------------------------------------------ framework fixes
def test_frames_take_at_most_half_the_context():
    g = FakeGateway()
    g.image_tokens = lambda: 1024
    s = session(g)
    s.submit_video(mjpeg(12), options={"max_frames": 30})
    parts = g.last("complete")["messages"][-1]["content"]
    assert sum(p["type"] == "image_url" for p in parts) == 4            # 8192 * 0.5 // 1024
    g.n_ctx = 91_000
    s.submit_video(mjpeg(12), options={"max_frames": 30})
    assert sum(p["type"] == "image_url" for p in g.last("complete")["messages"][-1]["content"]) == 12


@pytest.mark.parametrize("text,recorded", [("NO CHANGE", False), ("No change.", False), ("**no change**", False),
                                           ("(no output generated)", False), ("Andy sat down; no change in lighting.", True),
                                           ("A red ball moved right.", True)])
def test_no_change_descriptions_are_not_recorded(text, recorded):
    s = session(FakeGateway(vision_reply=text))
    out = s.submit_video(mjpeg(2))
    assert out["dropped"] is False and (out["entry"] is not None) is recorded


def test_traits_change_inside_the_persona_only_once():
    g = FakeGateway()
    original = copy.deepcopy(PERSONA)
    s = session(g, instructions=copy.deepcopy(PERSONA))
    s.set_traits({"openness": 5, "aggression": 39})
    drain(s.submit_text("hi", "Andy"))
    block = g.last()["messages"][0]["content"]
    assert '"openness": 5' in block and '"openness": 100' not in block and "Personality traits (0-100)" not in block
    note = text_of(g.last()["messages"][-1])
    assert "openness 100 -> 5" in note and "aggression" not in note      # only what moved
    assert PERSONA == original


def test_reopening_applies_the_clients_current_settings(tmp_path):
    g = FakeGateway()
    cfg = lambda p, c: SessionConfig()
    a, _ = SessionRegistry(JsonlConversationStore(tmp_path), g, cfg).open("default", "d", {"instructions": "old", "max_new_tokens": 10})
    reg = SessionRegistry(JsonlConversationStore(tmp_path), g, cfg)      # broker restart
    b, resumed = reg.open("default", "d", {"instructions": "new"})
    assert resumed and b.session_id == a.session_id
    assert b.config.instructions == "new" and b.config.max_new_tokens == 10
    reg.open("default", "d", {"max_new_tokens": 20})                      # already in memory
    assert JsonlConversationStore(tmp_path).load_session(a.session_id).config.max_new_tokens == 20


# ------------------------------------------------------------------ client over Pyro5
@pytest.fixture(params=["serpent", "marshal"])
def broker(request):
    before = Pyro5.api.config.SERIALIZER
    Pyro5.api.config.SERIALIZER = request.param                           # v6 uses marshal
    g = FakeGateway()
    reg = SessionRegistry(InMemoryConversationStore(), g, lambda p, c: SessionConfig())
    d = Pyro5.api.Daemon(host="127.0.0.1", port=0)
    uri = str(d.register(ConversationService(reg), objectId="conversation"))
    threading.Thread(target=d.requestLoop, daemon=True).start()
    yield uri, g, reg
    d.shutdown()
    Pyro5.api.config.SERIALIZER = before


def test_conversation_uri():
    assert conversation_uri("PYRO:void@zeus:3080") == "PYRO:conversation@zeus:3080"
    with pytest.raises(ValueError):
        conversation_uri("zeus:3080")


def test_client_every_call(broker):
    uri, g, _ = broker
    c = ConversationClient(uri, "t", persona=lambda: copy.deepcopy(PERSONA))
    assert list(c.sentences("hello", "Andy")) == ["Hello there.", "How are you today?"]
    assert c.video(mjpeg(3), ["Andy"])["entry"]["kind"] == "PERCEPTION"
    png = io.BytesIO()
    Image.new("RGB", (8, 8)).save(png, "PNG")
    assert "Andy shared an image" in c.image(png.getvalue(), "Describe.", "Andy")["entry"]["text"]
    doc = c.document("a.pdf", "text " * 50, "Andy", {"summarize": True})
    assert doc["accepted"] and doc["summary_entry"]
    assert c.event("The door opened.")["entry"]["kind"] == "NOTICE"
    import numpy
    with Pyro5.api.Proxy(uri) as p:
        a = numpy.zeros(1600, "float32")
        ev = list(p.submit_audio(c.open(), a.tobytes(), 16000, "float32", list(a.shape), "Andy"))
        assert ev[-1]["type"] == "turn_committed"
        assert p.submit_tool_request(c.open(), "time?")["response"] == "It is noon."
    assert [h["seq"] for h in c.history()] == list(range(1, len(c.history()) + 1))
    assert c.status()["state"] == "active"
    assert c.clear() > 0 and c.history() == []


def test_trait_edit_reaches_the_model_before_the_answer(broker):
    uri, g, _ = broker
    persona = copy.deepcopy(PERSONA)
    c = ConversationClient(uri, "t", persona=lambda: persona)
    list(c.sentences("one", "Andy"))
    persona["personality"]["adopt"]["traits"]["openness"] = 5              # a slider saved the file
    list(c.sentences("two", "Andy"))
    msgs = g.last()["messages"]
    assert '"openness": 5' in msgs[0]["content"] and "openness 100 -> 5" in text_of(msgs[-1])
    assert text_of(msgs[-1]).index("openness 100 -> 5") < text_of(msgs[-1]).index("two")
    assert c.sync_persona() == ""                                           # nothing more to send
    persona["instructions"].append("Speak French.")                         # a hand edit of anything else
    assert c.sync_persona() == "instructions"
    list(c.sentences("three", "Andy"))
    assert "Speak French." in g.last()["messages"][0]["content"]


def test_unreadable_persona_keeps_the_last_one(broker):
    uri, g, _ = broker
    bad = [False]

    def read():
        if bad[0]:
            return json.loads('{"half')
        return copy.deepcopy(PERSONA)

    c = ConversationClient(uri, "t", persona=read)
    list(c.sentences("one"))
    bad[0] = True
    assert list(c.sentences("two"))
    assert "Be brief." in g.last()["messages"][0]["content"]


def test_session_closed_on_the_broker_is_reopened(broker):
    uri, _, reg = broker
    c = ConversationClient(uri, "t")
    list(c.sentences("one"))
    old = c.open()
    reg.close(old)
    assert list(c.sentences("two")) and c.open() != old
    reg.close(c.open())
    assert c.event("x")["entry"]["seq"] == 1


def test_stopping_early_frees_the_lane_at_once(broker):
    uri, g, _ = broker
    g.reply, g.delay = "Alpha beta. " * 40, 0.02
    c = ConversationClient(uri, "t")
    it = c.sentences("talk")
    next(it)
    t0 = time.time()
    it.close()
    g.reply, g.delay = "Short.", 0
    assert list(c.sentences("again")) == ["Short."] and time.time() - t0 < 3
    first = [h for h in c.history() if h["kind"] == "REPLY"][0]
    assert first["status"] == "INTERRUPTED"


def test_failed_reply_raises_a_coded_error(broker):
    uri, g, _ = broker
    g.mode = "error"
    with pytest.raises(RuntimeError) as e:
        list(ConversationClient(uri, "t").sentences("hi"))
    assert "InferenceFailed" in str(e.value)


def test_only_the_newest_camera_lines_reach_the_prompt():
    g = FakeGateway()
    s = session(g)
    drain(s.submit_text("remember the dialogue", "Andy"))
    for i in range(20):
        g.vision_reply = f"Scene number {i}."
        s.submit_video(mjpeg(2))
        asked = "\n".join(text_of(m) for m in g.last("complete")["messages"])
        assert "Scene number" not in asked and "NO CHANGE" not in asked    # described on its own
        assert "remember the dialogue" in asked
    drain(s.submit_text("what now?", "Andy"))
    prompt = "\n".join(text_of(m) for m in g.last()["messages"])
    assert [i for i in range(20) if f"Scene number {i}." in prompt] == [17, 18, 19]
    assert "remember the dialogue" in prompt
    assert sum(h["kind"] == "PERCEPTION" for h in s.history()) == 20        # all stored
