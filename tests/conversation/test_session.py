"""ConversationSession, PromptAssembler and SessionRegistry against the fake gateway (design T1-T12)."""

import threading
import time

import pytest
from conftest import FakeGateway, drain, text_of

from conversation.assembler import PromptAssembler
from conversation.embeddings import InMemoryVectorIndex, MemoryIndexer
from conversation.model import (ConversationError, EntryKind, EntryStatus, Modality, SessionConfig, SessionRecord)
from conversation.registry import SessionRegistry
from conversation.session import ConversationSession
from conversation.store import InMemoryConversationStore, JsonlConversationStore


def make_session(gateway, config, store=None, **kw):
    store = store or InMemoryConversationStore()
    rec = SessionRecord("s1", "default", "test", config)
    store.create_session(rec)
    return ConversationSession(rec, store, gateway, **kw), store


def turn(session, text, **opts):
    events = drain(session.submit_text(text, "Andy", opts or None))
    assert events[0]["type"] == "turn_started"
    return events


# ---------------------------------------------------------------- T1: history reaches the model
def test_three_turns_carry_history(gateway, config):
    s, _ = make_session(gateway, config)
    for t in ("my name is Andy", "I like jazz", "what do you know about me?"):
        ev = turn(s, t)
        assert ev[-1]["type"] == "turn_committed" and ev[-1]["status"] == "COMMITTED"
    msgs = gateway.last()["messages"]
    assert msgs[0]["role"] == "developer"
    roles = [m["role"] for m in msgs[1:]]
    assert roles == ["user", "assistant", "user", "assistant", "user"]        # strict alternation
    assert "my name is Andy" in text_of(msgs[1]) and "I like jazz" in text_of(msgs[3])
    last = text_of(msgs[-1])
    assert last.startswith("[Andy ") and "[now " in last and "what do you know about me?" in last


def test_sentences_and_tokens_are_streamed(gateway, config):
    s, _ = make_session(gateway, config)
    ev = turn(s, "hi", emit_tokens=True)
    kinds = [e["type"] for e in ev]
    assert kinds[0] == "turn_started" and kinds[-1] == "turn_committed"
    assert [e["text"] for e in ev if e["type"] == "sentence"] == ["Hello there.", "How are you today?"]
    assert "".join(e["text"] for e in ev if e["type"] == "token") == "Hello there. How are you today?"
    assert ev[-1]["text"] == "Hello there. How are you today?"


# ---------------------------------------------------------------- T2: every kind of event is in the prompt
def test_events_of_every_kind_reach_the_next_prompt(gateway, config):
    s, _ = make_session(gateway, config)
    turn(s, "hello")
    s.add(EntryKind.NOTICE, Modality.SYSTEM, "system", "The front door opened.")
    s.add(EntryKind.NOTICE, Modality.TEXT, "Andy", "Andy started a 10 minute timer.")
    s.submit_video(_mjpeg(3), {"present": ["Andy"]})
    s.submit_document("notes.txt", "launch code ZEBRA-7")
    s.submit_tool_request("what time is it?", "Andy")
    turn(s, "what happened?")
    joined = "\n".join(text_of(m) for m in gateway.last()["messages"])
    for needle in ("[notice system", "The front door opened.", "[notice Andy", "timer",
                   "[perception camera", "Andy is at the desk.", "[document", "notes.txt",
                   "Executed `utils.get_the_time", "[tool result utils.get_the_time success]", "It is noon."):
        assert needle in joined, needle
    order = [joined.index(n) for n in ("front door", "[perception camera", "shared notes.txt", "[tool result utils")]
    assert order == sorted(order)                                                   # commit order


def test_persona_prefix_is_byte_stable(gateway, config):                              # T8 (prompt cache)
    s, _ = make_session(gateway, config)
    turn(s, "one")
    first = gateway.last()["messages"][0]["content"]
    time.sleep(1.1)
    turn(s, "two")
    assert gateway.last()["messages"][0]["content"] == first
    assert "[now 20" not in first                                                   # no timestamp in the prefix


def test_facts_and_traits_are_in_the_persona_and_noticed(gateway, config):
    s, _ = make_session(gateway, config)
    s.set_facts(["The office is upstairs.", "Guests use the side door."])
    s.set_traits({"openness": 80})
    turn(s, "hi")
    msgs = gateway.last()["messages"]
    assert "The office is upstairs." in msgs[0]["content"] and "openness 80" in msgs[0]["content"]
    assert "trait values just changed: openness 80" in text_of(msgs[-1])


# ---------------------------------------------------------------- T9, T10, T11: errors, deadlines, barge-in
def test_error_fails_the_reply_and_frees_the_lane(config):
    g = FakeGateway(mode="error")
    s, store = make_session(g, config)
    ev = turn(s, "hi")
    assert ev[-1]["type"] == "error" and ev[-1]["code"] == "InferenceFailed"
    reply = [e for e in store.load_entries("s1") if e.kind is EntryKind.REPLY][0]
    assert reply.status is EntryStatus.FAILED
    g.mode = "ok"
    assert turn(s, "again")[-1]["type"] == "turn_committed"                         # lane is free
    assert "Hello" not in "\n".join(text_of(m) for m in g.last()["messages"][1:-1])  # FAILED never shown (D4)


def test_hang_times_out_and_frees_the_lane():
    g = FakeGateway(mode="hang")
    cfg = SessionConfig(turn_timeout_s=0.5, speech_wait_s=1)
    s, _ = make_session(g, cfg)
    t0 = time.time()
    ev = turn(s, "hi")
    assert ev[-1]["type"] == "error" and time.time() - t0 < 5
    assert g.streams[-1].cancelled.is_set()                                          # connection closed
    g.mode = "ok"
    assert turn(s, "again")[-1]["status"] == "COMMITTED"


def test_interrupt_keeps_only_what_was_spoken(config):
    g = FakeGateway(reply="One two three. Four five six. Seven eight nine.", delay=0.05)
    s, _ = make_session(g, config)
    events = []
    started = threading.Event()

    def run():
        for e in s.submit_text("tell me something", "Andy"):
            events.append(e)
            if e["type"] == "sentence":
                started.set()

    th = threading.Thread(target=run)
    th.start()
    assert started.wait(5)
    turn_id = events[0]["turn_id"]
    entry = s.interrupt(turn_id, "One two three.")
    th.join(5)
    assert entry.status is EntryStatus.INTERRUPTED and entry.text == "One two three."
    assert events[-1]["type"] == "turn_committed" and events[-1]["status"] == "INTERRUPTED"
    assert g.streams[-1].cancelled.is_set()
    assert s.interrupt(turn_id, "ignored").text == "One two three."                  # idempotent
    turn(s, "go on")
    assert "One two three. [interrupted]" in "\n".join(text_of(m) for m in g.last()["messages"])


def test_client_closing_the_iterator_counts_as_interrupt(config):
    g = FakeGateway(reply="Alpha beta. Gamma delta. Epsilon zeta.", delay=0.02)
    s, store = make_session(g, config)
    it = s.submit_text("hi", "Andy")
    for e in it:
        if e["type"] == "sentence":
            break
    it.close()
    reply = [e for e in store.load_entries("s1") if e.kind is EntryKind.REPLY][0]
    assert reply.status is EntryStatus.INTERRUPTED and reply.text.startswith("Alpha beta.")
    assert turn(s, "next")[-1]["status"] == "COMMITTED"                              # lane released


def test_second_speaker_waits_then_gets_busy():
    g = FakeGateway(mode="hang")
    s, _ = make_session(g, SessionConfig(turn_timeout_s=3, speech_wait_s=0.3))
    it = s.submit_text("first", "Andy")
    next(it)                                                                          # holds the lane
    th = threading.Thread(target=lambda: list(it))
    th.start()
    ev = drain(s.submit_text("second", "Andy"))
    assert ev == [ev[0]] and ev[0]["type"] == "error" and ev[0]["code"] == "SessionBusy"
    th.join(5)


# ---------------------------------------------------------------- T4, T12: perception lane
def _mjpeg(n):
    import io
    from PIL import Image
    out = b""
    for i in range(n):
        buf = io.BytesIO()
        Image.new("RGB", (32, 32), (i * 40, 0, 0)).save(buf, format="JPEG")
        out += buf.getvalue()
    return out


def test_second_video_while_one_runs_is_dropped(config):
    g = FakeGateway(vision_delay=0.5)
    s, _ = make_session(g, config)
    results = []
    th = threading.Thread(target=lambda: results.append(s.submit_video(_mjpeg(4))))
    th.start()
    time.sleep(0.1)
    second = s.submit_video(_mjpeg(4))
    th.join(5)
    assert second == {"dropped": True, "entry": None, "speak": False}
    assert results[0]["dropped"] is False and results[0]["entry"]["kind"] == "PERCEPTION"
    assert len([r for r in g.requests if r["kind"] == "complete"]) == 1


def test_perception_does_not_block_speech(config):
    g = FakeGateway(vision_delay=2.0)
    s, _ = make_session(g, config)
    th = threading.Thread(target=lambda: s.submit_video(_mjpeg(2)))
    th.start()
    time.sleep(0.1)
    t0 = time.time()
    it = s.submit_text("quick question", "Andy")
    first_sentence = next(e for e in it if e["type"] == "sentence")
    assert time.time() - t0 < 0.5 and first_sentence
    list(it)
    th.join(5)


def test_video_frames_ride_only_on_the_current_request(config):
    g = FakeGateway()
    s, _ = make_session(g, config)
    s.submit_video(_mjpeg(3))
    req = g.last("complete")
    parts = req["messages"][-1]["content"]
    assert sum(p.get("type") == "image_url" for p in parts) == 3
    assert req["sampling"]["penalties"] == "media"
    turn(s, "what did you see?")
    for m in g.last()["messages"]:
        assert isinstance(m["content"], str)                                          # no media in history


# ---------------------------------------------------------------- T5: concurrent producers
def test_concurrent_events_keep_seq_unique_and_gapless(tmp_path, config):
    g = FakeGateway(delay=0.001)
    store = JsonlConversationStore(tmp_path)
    s, _ = make_session(g, config, store)

    def producer(n):
        for i in range(60):
            s.add(EntryKind.NOTICE, Modality.SYSTEM, f"p{n}", f"event {i}")

    threads = [threading.Thread(target=producer, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for _ in range(3):
        turn(s, "hi")
    for t in threads:
        t.join()
    mem = s.history(0, 10_000)
    seqs = [e["seq"] for e in mem]
    assert seqs == list(range(1, len(seqs) + 1))
    replay = [e.to_dict() for e in store.load_entries("s1")]
    assert replay == mem


# ---------------------------------------------------------------- retention, recall
def test_retention_hides_and_archives_old_entries(config):
    now = [1_000_000.0]
    g = FakeGateway()
    cfg = SessionConfig(history_retention_s=100)
    store = InMemoryConversationStore()
    rec = SessionRecord("s1", "default", "t", cfg)
    store.create_session(rec)
    s = ConversationSession(rec, store, g, clock=lambda: now[0])
    s.add(EntryKind.NOTICE, Modality.SYSTEM, "system", "ancient event")
    now[0] += 500
    s.add(EntryKind.NOTICE, Modality.SYSTEM, "system", "recent event")
    assert [e["text"] for e in s.history()] == ["recent event"]
    drain(s.submit_text("hi", "Andy"))
    joined = "\n".join(text_of(m) for m in g.last()["messages"])
    assert "recent event" in joined and "ancient event" not in joined
    assert s.apply_retention() == 1 and store.archived["s1"][0].text == "ancient event"


class KeywordEmbedder:
    """Deterministic toy embedder: one dimension per keyword."""
    model, dims = "toy", 4
    words = ["guitar", "jazz", "paris", "dentist"]

    def embed(self, texts):
        return [[1.0 if w in t.lower() else 0.0 for w in self.words] + [0.01] for t in texts]


def test_recall_brings_back_old_relevant_entries(config):
    g = FakeGateway()
    indexer = MemoryIndexer(KeywordEmbedder(), InMemoryVectorIndex())
    cfg = SessionConfig(recall_k=2, recall_min_score=0.5)
    s, _ = make_session(g, cfg, indexer=indexer)
    s.add(EntryKind.NOTICE, Modality.TEXT, "Andy", "Andy's dentist appointment is Tuesday at 3.")
    for i in range(40):                                                               # push it out of the recent window
        s.add(EntryKind.NOTICE, Modality.SYSTEM, "system", f"filler {i}")
    assert indexer.wait_idle()
    drain(s.submit_text("When is my dentist visit?", "Andy"))
    last = text_of(g.last()["messages"][-1])
    assert "[recalled from earlier" in last and "dentist appointment is Tuesday" in last
    assert s.status()["token_telemetry"]["recalled"] == 1


# ---------------------------------------------------------------- registry: D1, restart
def test_registry_one_session_per_device_and_resume_after_restart(tmp_path):
    g = FakeGateway()
    cfg_for = lambda p, c: SessionConfig(instructions=f"persona {p}")
    reg = SessionRegistry(JsonlConversationStore(tmp_path), g, cfg_for)
    a, resumed = reg.open("void", "thinkpad")
    assert not resumed
    b, resumed = reg.open("void", "thinkpad")
    assert resumed and b is a
    c, _ = reg.open("void", "kiosk")
    assert c.session_id != a.session_id
    drain(a.submit_text("remember the number 7", "Andy"))
    # broker restart: a new registry over the same directory
    reg2 = SessionRegistry(JsonlConversationStore(tmp_path), g, cfg_for)
    again, resumed = reg2.open("void", "thinkpad")
    assert resumed and again.session_id == a.session_id
    drain(again.submit_text("what number?", "Andy"))
    assert "remember the number 7" in "\n".join(text_of(m) for m in g.last()["messages"])
    reg2.close(again.session_id)
    with pytest.raises(ConversationError) as ei:
        reg2.get(again.session_id)
    assert str(ei.value).startswith("[SessionClosed]")


def test_reply_in_flight_at_crash_is_failed_on_resume(tmp_path, config):
    g = FakeGateway(mode="hang")
    store = JsonlConversationStore(tmp_path)
    reg = SessionRegistry(store, g, lambda p, c: SessionConfig(turn_timeout_s=30))
    s, _ = reg.open("void", "dev")
    it = s.submit_text("hi", "Andy")
    next(it)                                                                          # REPLY is PENDING on disk
    reg2 = SessionRegistry(JsonlConversationStore(tmp_path), FakeGateway(), lambda p, c: SessionConfig())
    resumed = reg2.get(s.session_id)
    replies = [e for e in resumed.history() if e["kind"] == "REPLY"]
    assert replies[0]["status"] == "FAILED" and replies[0]["meta"]["failed_on_load"]
    it.close()
