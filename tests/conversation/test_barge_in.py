"""Barge-in on the broker and the client: a reply is cut down to what was spoken, even after it was finished."""

import threading

import Pyro5.api
import pytest
from conftest import FakeGateway, text_of

from conversation.client import ConversationClient
from conversation.embeddings import InMemoryVectorIndex, MemoryIndexer
from conversation.model import ConversationError, SessionConfig
from conversation.registry import SessionRegistry
from conversation.service import ConversationService
from conversation.store import InMemoryConversationStore, JsonlConversationStore

FULL = "Hello there. How are you today?"      # FakeGateway's reply


class Embedder:
    model, dims = "fake", 2

    def __init__(self):
        self.texts = []

    def embed(self, texts):
        self.texts += texts
        return [[1.0, float(len(t))] for t in texts]


def make(store=None, indexer=None):
    gw = FakeGateway()
    reg = SessionRegistry(store or InMemoryConversationStore(), gw, lambda p, c: SessionConfig(user_name="Andy"), indexer=indexer)
    s, _ = reg.open("default", "pc")
    return s, gw, reg


def turn(s, text="hi"):
    events = list(s.submit_text(text, "Andy"))
    assert events[-1]["type"] == "turn_committed"
    return events[0]["turn_id"]


def reply(s):
    return [e for e in s.history(0, 100) if e["kind"] == "REPLY"][-1]


@pytest.mark.parametrize("spoken", ["Hello there.", "Hello there. How are", "  Hello   there.\nHow ", ""])
def test_a_finished_reply_is_cut_to_what_was_spoken(spoken):
    s, gw, _ = make()
    t = turn(s)
    e = s.interrupt(t, spoken)
    want = " ".join(spoken.split())
    assert (e.status.value, e.text) == ("INTERRUPTED", want)
    r = reply(s)
    assert (r["status"], r["text"], r["meta"]["generated"]) == ("INTERRUPTED", want, FULL)
    list(s.submit_text("go on", "Andy"))
    seen = "\n".join(text_of(m) for m in gw.requests[-1]["messages"])
    said = "\n".join(text_of(m) for m in gw.requests[-1]["messages"] if m["role"] == "assistant")
    assert "today" not in said and f"{want} [interrupted]".strip() in said
    notice = text_of(gw.requests[-1]["messages"][-1])
    assert f'which was: "{FULL[len(want):].strip()}"' in notice and "was interrupted" in notice
    assert r["meta"]["unspoken"] == FULL[len(want):].strip()


def test_everything_spoken_changes_nothing():
    s, _, _ = make()
    t = turn(s)
    assert s.interrupt(t, FULL).status.value == "COMMITTED"
    assert "generated" not in reply(s)["meta"]


def test_only_shortened_never_rewritten():
    s, _, _ = make()
    t = turn(s)
    for other in ("Goodbye.", "Hello there. How are you today? And more", "there. How"):
        with pytest.raises(ConversationError, match="InvalidArgument"):
            s.interrupt(t, other)
    assert reply(s)["text"] == FULL and reply(s)["status"] == "COMMITTED"


def test_repeating_is_harmless_and_a_shorter_cut_wins():
    s, _, _ = make()
    t = turn(s)
    s.interrupt(t, "Hello there. How")
    s.interrupt(t, "Hello there. How")
    s.interrupt(t, "Hello there. How are you")      # a late, longer report: the shorter one stands
    assert reply(s)["text"] == "Hello there. How"
    s.interrupt(t, "Hello there.")
    assert reply(s)["text"] == "Hello there." and reply(s)["meta"]["generated"] == FULL


def test_an_older_reply_is_left_alone():
    s, _, _ = make()
    old = turn(s, "one")
    turn(s, "two")
    s.interrupt(old, "Hello")
    assert [e["status"] for e in s.history(0, 100) if e["kind"] == "REPLY"] == ["COMMITTED", "COMMITTED"]


def test_after_an_erase_there_is_nothing_to_cut():
    s, _, _ = make()
    t = turn(s)
    s.clear()
    s.interrupt(t, "Hello there.")
    assert s.history(0, 100) == []


def test_a_failed_reply_stays_failed():
    s, gw, _ = make()
    gw.mode = "error"
    events = list(s.submit_text("hi", "Andy"))
    t = events[0]["turn_id"]
    assert s.interrupt(t, "").status.value == "FAILED"


def test_the_cut_survives_a_restart(tmp_path):
    s, _, _ = make(JsonlConversationStore(tmp_path))
    s.interrupt(turn(s), "Hello there.")
    again, _, _ = make(JsonlConversationStore(tmp_path))
    r = reply(again)
    assert (r["status"], r["text"], r["meta"]["generated"]) == ("INTERRUPTED", "Hello there.", FULL)


def test_the_unspoken_words_leave_the_search_index():
    emb, index = Embedder(), InMemoryVectorIndex()
    indexer = MemoryIndexer(emb, index)
    s, _, _ = make(indexer=indexer)
    t = turn(s)
    assert indexer.wait_idle() and any("today" in x for x in emb.texts)
    s.interrupt(t, "Hello there.")
    assert indexer.wait_idle() and emb.texts[-1].endswith("Hello there.")
    rid = reply(s)["entry_id"]
    ids = [i for i, _ in index.search(s.session_id, "fake", [1.0, 1.0], 50)]
    assert ids.count(rid) == 1
    s.interrupt(t, "")
    assert indexer.wait_idle()
    assert rid not in [i for i, _ in index.search(s.session_id, "fake", [1.0, 1.0], 50)]


def test_interrupting_while_it_still_generates_keeps_what_was_spoken():
    s, gw, _ = make()
    gw.delay = 0.05
    events, it = [], s.submit_text("hi", "Andy")
    for ev in it:
        events.append(ev)
        if ev["type"] == "sentence":
            s.interrupt(ev["turn_id"], "Hello")
    assert reply(s)["status"] == "INTERRUPTED" and reply(s)["text"] == "Hello"
    m = reply(s)["meta"]                    # it was still writing: what it had written so far is kept too
    assert m["generated"].startswith("Hello there.") and ("Hello " + m["unspoken"]).split() == m["generated"].split()


def test_the_rest_is_offered_only_when_asked_for():
    s, gw, _ = make()
    s.interrupt(turn(s), "Hello there.")
    gw.reply = "Something else entirely."
    for text, offered in (("what time is it?", False), ("what were you saying?", True), ("thanks", False), ("go on", True)):
        turn(s, text)
        assert ("Nobody has heard the rest" in text_of(gw.requests[-1]["messages"][-1])) is offered, text


def test_nothing_is_offered_when_everything_was_said_or_erased():
    s, gw, _ = make()
    s.interrupt(turn(s), FULL)
    turn(s, "next")
    assert "Nobody has heard" not in text_of(gw.requests[-1]["messages"][-1])
    s.interrupt(turn(s, "again"), "Hello there.")
    s.clear()
    turn(s, "fresh start")
    assert "Nobody has heard" not in text_of(gw.requests[-1]["messages"][-1])


def test_only_the_latest_cut_is_offered_and_a_later_cut_updates_it():
    s, gw, _ = make()
    s.interrupt(turn(s, "one"), "Hello there.")
    t = turn(s, "two")
    s.interrupt(t, "Hello there. How are")
    s.interrupt(t, "Hello there. How")
    turn(s, "go on")
    last = text_of(gw.requests[-1]["messages"][-1])
    assert last.count("Nobody has heard") == 1 and 'which was: "are you today?"' in last


def test_the_camera_is_not_told_about_it():
    s, gw, _ = make()
    s.interrupt(turn(s), "Hello there.")
    s.submit_image(b"\xff\xd8\xff\xe0" + b"0" * 64, "What is it?", "Andy")
    assert all("Nobody has heard" not in text_of(m) for m in gw.requests[-1]["messages"])


# ------------------------------------------------------------------ the client, over Pyro5
@pytest.fixture()
def client():
    before, Pyro5.api.config.SERIALIZER = Pyro5.api.config.SERIALIZER, "marshal"
    gw = FakeGateway()
    reg = SessionRegistry(InMemoryConversationStore(), gw, lambda p, c: SessionConfig(user_name="Andy"))
    daemon = Pyro5.api.Daemon(host="127.0.0.1", port=0)
    uri = str(daemon.register(ConversationService(reg), objectId="conversation"))
    threading.Thread(target=daemon.requestLoop, daemon=True).start()
    yield ConversationClient(uri, "pc"), gw
    daemon.shutdown()
    Pyro5.api.config.SERIALIZER = before


def test_client_interrupts_a_finished_reply(client):
    c, _ = client
    assert c.interrupt("anything") is None                  # nothing was ever said
    assert " ".join(c.sentences("hi", "Andy")) == FULL
    assert c.interrupt("Hello there.")["text"] == "Hello there."
    assert c.history()[-1]["status"] == "INTERRUPTED"


def test_client_interrupts_from_another_thread_while_streaming(client):
    c, gw = client
    gw.delay = 0.05
    got = []
    for s in c.sentences("hi", "Andy"):
        got.append(s)
        t = threading.Thread(target=c.interrupt, args=("Hello",))
        t.start()
        t.join(5)
        break
    assert c.history()[-1]["text"] == "Hello" and c.history()[-1]["status"] == "INTERRUPTED"


def test_client_survives_a_broker_that_forgot_the_turn(client):
    c, _ = client
    list(c.sentences("hi", "Andy"))
    c._turn = (c._turn[0], "no-such-turn")
    assert c.interrupt("Hello") is None


def test_a_new_turn_replaces_the_old_one_at_once(client):
    c, gw = client
    list(c.sentences("one", "Andy"))
    first = c._turn
    gw.mode = "error"
    with pytest.raises(RuntimeError):
        list(c.sentences("two", "Andy"))
    assert c._turn != first                                 # an interrupt now can't cut the older reply


def test_a_turn_that_never_started_leaves_nothing_to_interrupt(client, monkeypatch):
    c, _ = client
    list(c.sentences("one", "Andy"))

    def down():
        raise RuntimeError("broker down")
    monkeypatch.setattr(c, "sync_persona", down)
    with pytest.raises(RuntimeError, match="down"):
        list(c.sentences("two", "Andy"))
    assert c.interrupt("Hello") is None
