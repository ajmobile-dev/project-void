"""Records, the JSONL and in-memory stores (design T6, T7)."""

import json

import pytest

from conversation.model import (ConversationError, EntryKind, EntryStatus, Modality, SessionConfig, SessionRecord,
                                TimelineEntry)
from conversation.store import InMemoryConversationStore, JsonlConversationStore


def entry(sid, seq, kind=EntryKind.UTTERANCE, status=EntryStatus.COMMITTED, text="hi", committed_at=None):
    e = TimelineEntry(session_id=sid, kind=kind, modality=Modality.TEXT, actor="Andy", text=text, status=status)
    e.seq = seq
    if committed_at is not None:
        e.committed_at = committed_at
    return e


def test_entry_round_trip_and_enum_names():
    e = entry("s1", 3, meta := None) if False else entry("s1", 3)
    d = e.to_dict()
    assert d["kind"] == "UTTERANCE" and d["modality"] == "TEXT" and d["status"] == "COMMITTED"
    assert json.loads(json.dumps(d)) == d                      # serpent/JSON-safe
    assert TimelineEntry.from_dict(d) == e
    assert [k.value for k in EntryKind] == ["UTTERANCE", "REPLY", "PERCEPTION", "DOCUMENT", "TOOL_CALL",
                                            "TOOL_RESULT", "NOTICE"]


def test_config_round_trip_and_merge():
    c = SessionConfig(facts=["The office is upstairs."], traits={"openness": 70})
    assert SessionConfig.from_dict(c.to_dict()) == c
    m = c.merged({"max_new_tokens": 99, "not_a_field": 1})
    assert m.max_new_tokens == 99 and m.facts == c.facts


@pytest.fixture(params=["memory", "jsonl"])
def store(request, tmp_path):
    return InMemoryConversationStore() if request.param == "memory" else JsonlConversationStore(tmp_path)


def test_store_lifecycle(store):
    rec = SessionRecord("s1", "p", "dev", SessionConfig())
    store.create_session(rec)
    assert store.find_open_session("p", "dev") == "s1"
    store.append(entry("s1", 1))
    pending = entry("s1", 2, EntryKind.REPLY, EntryStatus.PENDING, "")
    store.append(pending)
    store.update_status("s1", pending.entry_id, EntryStatus.COMMITTED, "hello", 123.0)
    loaded = store.load_entries("s1")
    assert [e.seq for e in loaded] == [1, 2]
    assert loaded[1].status is EntryStatus.COMMITTED and loaded[1].text == "hello"
    store.close_session("s1", 5.0)
    assert store.find_open_session("p", "dev") is None
    with pytest.raises(ConversationError) as ei:
        store.load_session("nope")
    assert str(ei.value).startswith("[SessionNotFound]")


def test_pending_becomes_failed_on_load_and_is_persisted_once(store):
    store.create_session(SessionRecord("s1", "p", "d", SessionConfig()))
    store.append(entry("s1", 1, EntryKind.REPLY, EntryStatus.PENDING, ""))
    first = store.load_entries("s1")
    assert first[0].status is EntryStatus.FAILED and first[0].meta["failed_on_load"]
    again = store.load_entries("s1")
    assert again[0].status is EntryStatus.FAILED


def test_archive_and_clear_keep_numbering(store):
    store.create_session(SessionRecord("s1", "p", "d", SessionConfig()))
    store.append(entry("s1", 1, committed_at=100.0))
    store.append(entry("s1", 2, committed_at=200.0))
    store.append(entry("s1", 3, committed_at=300.0))
    assert store.archive_before("s1", 250.0) == 2
    assert [e.seq for e in store.load_entries("s1")] == [3]
    assert store.clear("s1") == 1
    assert store.load_entries("s1") == []
    assert store.max_seq("s1") == 3                           # numbering never restarts


def test_jsonl_skips_half_written_last_line(tmp_path, capsys):
    store = JsonlConversationStore(tmp_path)
    store.create_session(SessionRecord("s1", "p", "d", SessionConfig()))
    store.append(entry("s1", 1, text="kept"))
    with open(tmp_path / "s1.jsonl", "a") as f:
        f.write('{"op": "append", "entry": {"entry_id": "x", "sess')   # crash mid-write
    loaded = store.load_entries("s1")
    assert [e.text for e in loaded] == ["kept"]
    assert "half-written" in capsys.readouterr().out


def test_jsonl_survives_a_new_store_instance(tmp_path):
    JsonlConversationStore(tmp_path).create_session(SessionRecord("s1", "p", "d", SessionConfig(facts=["f"])))
    JsonlConversationStore(tmp_path).append(entry("s1", 1))
    fresh = JsonlConversationStore(tmp_path)
    assert fresh.load_session("s1").config.facts == ["f"]
    assert len(fresh.load_entries("s1")) == 1


def test_jsonl_rejects_unsafe_session_ids(tmp_path):
    with pytest.raises(ConversationError):
        JsonlConversationStore(tmp_path).load_session("../../etc/passwd")
