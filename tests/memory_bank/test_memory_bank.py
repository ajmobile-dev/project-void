"""
The memory bank against a real PostgreSQL (schema created in a scratch database, dropped at the end).
Set VOID_TEST_DSN to a server where the user may create databases; without it only the pure tests run.
"""

import io
import os
import re
import sys
import time
import uuid
import zlib
from pathlib import Path

import numpy
import pytest
from PIL import Image

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "custom_libs"))
sys.path.insert(0, str(REPO / "tests/conversation"))

from conftest import FakeGateway, text_of                                                            # noqa: E402
from conversation.model import (ConversationError, EntryKind, EntryStatus, Modality, SessionConfig,  # noqa: E402
                                SessionRecord, TimelineEntry)
from conversation.registry import SessionRegistry                                                    # noqa: E402
from conversation.store import InMemoryConversationStore                                             # noqa: E402
from memory_bank.bank import BankIndexer, MemoryBank, split_text, vector_literal                     # noqa: E402
from memory_bank.provenance import default_trust, parse_model                                        # noqa: E402

DSN = os.environ.get("VOID_TEST_DSN", "")
needs_db = pytest.mark.skipif(not DSN, reason="VOID_TEST_DSN is not set")


# ------------------------------------------------------------------ pure
@pytest.mark.parametrize("reported, name, trust", [
    ("/Users/python/core_models/gguf/x/gemma-4-E4B_q4_0-it.gguf", "gemma-4-e4b-it-q4_0", 35),
    ("gemma-4-E4B-it-qat-q4_0.gguf", "gemma-4-e4b-it-q4_0", 35),
    ("gemma-4-12b-it-qat-q4_0.gguf", "gemma-4-12b-it-q4_0", 55),
    ("gemma-4-26B_q4_0-it.gguf", "gemma-4-26b-it-q4_0", 65),
    ("gemma-4-31b-it-qat-q4_0.gguf", "gemma-4-31b-it-q4_0", 75),
    ("gemma-4-E2B_q4_0-it.gguf", "gemma-4-e2b-it-q4_0", 20),
    ("opus-312m-it.gguf", "opus-312m-it", 10),                  # Andy's example: triple-check it
    ("whisper-tiny.en", "whisper-tiny.en", 10),
])
def test_model_names(reported, name, trust):
    p = parse_model(reported)
    assert (p["name"], p["trust"]) == (name, trust)


def test_trust_grows_with_size():
    assert [default_trust(s) for s in ("312m", "e2b", "e4b", "12b", "26b", "31b", "")] == [10, 20, 35, 55, 65, 75, 10]


@pytest.mark.parametrize("text", ["", "short", "word " * 3000, "x" * 5000, "Para one.\n\n" * 900, "é🙂 " * 2000])
def test_chunks_cover_the_text(text):
    pieces = split_text(text)
    covered = 0
    for start, piece in pieces:
        assert text[start:start + len(piece)] == piece and len(piece) <= 1600
        assert text[covered:start].strip() == ""
        covered = max(covered, start + len(piece))
    assert text[covered:].strip() == ""


def test_unusable_vectors_are_refused():
    assert vector_literal([0.0] * 768) is None and vector_literal([1.0] * 10) is None
    assert vector_literal([float("nan")] * 768) is None and vector_literal([1.0] * 768)


# ------------------------------------------------------------------ fakes with meaning
TOPICS = {"dog": 0, "puppy": 0, "labrador": 0, "car": 1, "vehicle": 1, "engine": 1, "garden": 2, "roses": 2,
          "birthday": 3, "cake": 3, "red": 4, "blue": 5}


def meaning(text):
    v = numpy.zeros(768)
    for w in re.findall(r"[a-z]+", text.lower()):
        if w in TOPICS:
            v[TOPICS[w]] += 1
    if not v.any():
        v[100 + zlib.crc32(text.encode()) % 600] = 1.0      # unrelated texts are unrelated
    return v.tolist()


class Text:
    model = "fake-text"
    down = False

    def __init__(self):
        self.calls = 0

    def embed(self, texts):
        if self.down:
            raise OSError("embedder down")
        self.calls += len(texts)
        return [meaning(t) for t in texts]

    def embed_query(self, text):
        return self.embed([text])[0]


class Vision:
    model = "fake-vision"

    def embed_images(self, images):
        out = []
        for data in images:
            r, g, b = Image.open(io.BytesIO(data)).convert("RGB").getpixel((0, 0))
            v = [0.0] * 768
            v[4], v[5], v[6] = r / 255, b / 255, 0.01
            out.append(v)
        return out

    def embed_texts(self, texts):
        return [meaning(t) for t in texts]


def picture(color):
    b = io.BytesIO()
    Image.new("RGB", (20, 10), color).save(b, "PNG")
    return b.getvalue()


@pytest.fixture(scope="module")
def dsn():
    if not DSN:
        pytest.skip("VOID_TEST_DSN is not set")
    import psycopg
    from psycopg.conninfo import make_conninfo
    name = f"void_test_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(DSN, autocommit=True) as c:
        c.execute(f'CREATE DATABASE "{name}"')
    yield make_conninfo(DSN, dbname=name)
    with psycopg.connect(DSN, autocommit=True) as c:
        c.execute(f'DROP DATABASE "{name}" WITH (FORCE)')


@pytest.fixture()
def bank(dsn):
    b = MemoryBank(dsn, Text(), Vision())
    with b.db.tx() as c:
        c.execute("TRUNCATE memory.sessions, memory.documents, memory.images, memory.embedders CASCADE")
    yield b
    b.close()


def session(store, sid=None, persona="default", client="pc", created=None):
    r = SessionRecord(sid or uuid.uuid4().hex, persona, client, SessionConfig(user_name="Andy"), created or time.time())
    store.create_session(r)
    return r


def entry(sid, seq, text="hello", kind=EntryKind.UTTERANCE, actor="Andy", model=None, **k):
    return TimelineEntry(session_id=sid, seq=seq, kind=kind, modality=k.pop("modality", Modality.TEXT), actor=actor, text=text,
                         meta={"model": model} if model else {}, **k)


def put(bank, sid, seq, text, **k):
    e = entry(sid, seq, text, **k)
    bank.store.append(e)
    bank.index_entries([e])
    return e


# ------------------------------------------------------------------ the store behaves like the reference one
@pytest.fixture(params=["memory", "postgres"])
def store(request):
    if request.param == "memory":
        return InMemoryConversationStore()
    return request.getfixturevalue("bank").store


def test_store_contract(store):
    r = session(store, created=100.0)
    assert store.load_session(r.session_id).to_dict() == r.to_dict()
    assert store.find_open_session("default", "pc") == r.session_id
    newer = session(store, created=200.0)
    assert store.find_open_session("default", "pc") == newer.session_id and store.find_open_session("x", "pc") is None
    store.close_session(newer.session_id, 300.0)
    assert store.find_open_session("default", "pc") == r.session_id
    cfg = SessionConfig(user_name="Andy", facts=["likes 'quotes' and \"quotes\""])
    store.update_config(r.session_id, cfg)
    assert store.load_session(r.session_id).config == cfg
    with pytest.raises(ConversationError, match="SessionNotFound"):
        store.load_session("nope")
    a = entry(r.session_id, 1, "It's 100% \\ ; DROP TABLE -- 🙂", observed_at=5.0, committed_at=10.0)
    b = entry(r.session_id, 2, "", kind=EntryKind.REPLY, status=EntryStatus.PENDING)
    store.append(a), store.append(b)
    assert store.load_entries(r.session_id)[0].to_dict() == a.to_dict()
    store.update_status(r.session_id, b.entry_id, EntryStatus.COMMITTED, "done", 20.0, {"k": {"n": 1}})
    got = store.load_entries(r.session_id)[1]
    assert (got.status, got.text, got.committed_at) == (EntryStatus.COMMITTED, "done", 20.0) or got.meta.get("failed_on_load")
    c = entry(r.session_id, 3, "later", committed_at=50.0)
    store.append(c)
    assert store.archive_before(r.session_id, 15.0) == 1
    assert a.entry_id not in [e.entry_id for e in store.load_entries(r.session_id)]
    assert store.clear(r.session_id) == 2
    assert store.load_entries(r.session_id) == [] and store.max_seq(r.session_id) == 3


def test_a_reply_cut_off_by_a_crash_comes_back_failed(store):
    r = session(store)
    e = entry(r.session_id, 1, "", kind=EntryKind.REPLY, status=EntryStatus.PENDING)
    store.append(e)
    for _ in range(2):
        [got] = store.load_entries(r.session_id)
        assert got.status is EntryStatus.FAILED and got.meta["failed_on_load"] is True


def test_text_postgres_cannot_hold_is_cleaned(bank):
    r = session(bank.store)
    bank.store.append(entry(r.session_id, 1, "a\x00b \ud800 c", model="m\x00x"))
    [got] = bank.store.load_entries(r.session_id)
    assert got.text.startswith("ab ") and got.text.endswith(" c")


def test_a_dropped_connection_is_replaced(bank):
    r = session(bank.store)
    with bank.db.tx(), bank.db.tx():
        pass                                                    # two idle connections
    with bank.db.tx() as c:
        c.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE pid <> pg_backend_pid() AND datname = current_database() "
                  "AND application_name = 'void-memory'")
    bank.store.append(entry(r.session_id, 1))
    import psycopg
    with pytest.raises(psycopg.OperationalError):
        with bank.db.tx() as c:
            c.execute("SELECT pg_terminate_backend(pg_backend_pid())")
    bank.store.append(entry(r.session_id, 2))
    assert bank.store.max_seq(r.session_id) == 2


# ------------------------------------------------------------------ provenance and reviews
def test_every_session_knows_its_models(bank):
    bank.store.current_model = lambda: "gemma-4-E4B_q4_0-it.gguf"
    r = session(bank.store)
    put(bank, r.session_id, 1, "hello")
    put(bank, r.session_id, 2, "hi", kind=EntryKind.REPLY, model="gemma-4-E4B_q4_0-it.gguf")
    put(bank, r.session_id, 3, "hi again", kind=EntryKind.REPLY, model="/x/gemma-4-12b-it-qat-q4_0.gguf")
    with bank.db.tx() as c:
        rows = c.execute("SELECT model, records FROM memory.session_models WHERE session_id = %s ORDER BY trust", (r.session_id,)).fetchall()
        opened = c.execute("SELECT name FROM memory.sessions JOIN memory.models USING (model_id) WHERE session_id = %s",
                           (r.session_id,)).fetchone()["name"]
    assert [(x["model"], x["records"]) for x in rows] == [("gemma-4-e4b-it-q4_0", 1), ("gemma-4-12b-it-q4_0", 1)]
    assert opened == "gemma-4-e4b-it-q4_0"


def test_a_smarter_model_knows_what_to_check_and_how_hard(bank):
    r = session(bank.store)
    tiny = put(bank, r.session_id, 1, "from the tiny one", kind=EntryKind.REPLY, model="opus-312m-it.gguf")
    e4b = put(bank, r.session_id, 2, "from e4b", kind=EntryKind.REPLY, model="gemma-4-E4B_q4_0-it.gguf")
    big = put(bank, r.session_id, 3, "from 31b", kind=EntryKind.REPLY, model="gemma-4-31b-it-qat-q4_0.gguf")
    put(bank, r.session_id, 4, "from Andy")
    todo = {x["entry_id"]: x["checks"] for x in bank.needs_review("gemma-4-12b-it-q4_0")}
    assert todo == {tiny.entry_id: 3, e4b.entry_id: 2}
    assert bank.needs_review("gemma-4-31b-it-q4_0")[0]["entry_id"] == tiny.entry_id        # the shakiest first
    bank.review(e4b.entry_id, "confirmed", reviewer_model="gemma-4-12b-it-q4_0")
    assert e4b.entry_id not in {x["entry_id"] for x in bank.needs_review("gemma-4-12b-it-q4_0")}
    assert e4b.entry_id in {x["entry_id"] for x in bank.needs_review("gemma-4-31b-it-q4_0")}  # smarter still looks
    bank.review(tiny.entry_id, "confirmed", reviewed_by="Andy")
    assert tiny.entry_id not in {x["entry_id"] for x in bank.needs_review("claude-opus-5-5")}  # a person settles it
    assert big.entry_id in {x["entry_id"] for x in bank.needs_review("claude-opus-5-5")}


def test_reviews_never_change_the_record(bank):
    import psycopg
    r = session(bank.store)
    e = put(bank, r.session_id, 1, "The dog is a poodle", kind=EntryKind.REPLY, actor="alba", model="gemma-4-E2B_q4_0-it.gguf")
    bank.review(e.entry_id, "corrected", reviewer_model="gemma-4-31b-it-q4_0", correction="The dog is a labrador")
    bank.review(e.entry_id, "corrected", reviewer_model="gemma-4-12b-it-q4_0", correction="The dog is a beagle")  # later, but trusted less
    bank.review(e.entry_id, "unsure", reviewer_model="claude-opus-5-5")
    [m] = bank.recall("dog")
    assert m.text == "The dog is a labrador" and m.reviewer == "gemma-4-31b-it-q4_0" and "corrected by" in m.line()
    bank.review(e.entry_id, "corrected", reviewed_by="Andy", correction="The dog is a mutt")
    bank.review(e.entry_id, "corrected", reviewer_model="claude-opus-5-5", correction="The dog is a cat")       # later, but not a person
    assert bank.recall("dog")[0].text == "The dog is a mutt"
    assert bank.store.load_entries(r.session_id)[0].text == "The dog is a poodle"
    with pytest.raises(psycopg.errors.RaiseException):
        with bank.db.tx() as c:
            c.execute("UPDATE memory.reviews SET verdict = 'confirmed'")
    with pytest.raises(psycopg.errors.CheckViolation):
        bank.review(e.entry_id, "corrected", reviewed_by="Andy")
    with pytest.raises(psycopg.errors.CheckViolation):
        bank.review(e.entry_id, "confirmed")


# ------------------------------------------------------------------ recall
def test_recall_by_meaning_by_words_and_across_sessions(bank):
    a, b = session(bank.store, persona="p1"), session(bank.store, persona="p2")
    dog = put(bank, a.session_id, 1, "We adopted a labrador")
    car = put(bank, b.session_id, 1, "The engine needs oil, part number ZX-9981")
    assert [m.id for m in bank.recall("puppy")] == [dog.entry_id]                   # no shared word
    assert [m.id for m in bank.recall("ZX-9981")] == [car.entry_id]                 # no shared meaning
    assert bank.recall("quantum chromodynamics") == []
    assert bank.recall("puppy", persona_id="p2") == [] and bank.recall("puppy", session_id=b.session_id) == []
    assert bank.recall("puppy", exclude={dog.entry_id}) == []


def test_one_shared_word_does_not_beat_meaning(bank):
    r = session(bank.store)
    labrador = put(bank, r.session_id, 1, "labrador", observed_at=1.0)
    for i in range(2, 6):
        put(bank, r.session_id, i, f"vehicle number {i} gets cleaned")
    put(bank, r.session_id, 6, "dog vehicle vehicle gets")                # a little meaning plus a shared word
    assert bank.recall("puppy gets")[0].id == labrador.entry_id


def test_trust_does_not_beat_relevance(bank):
    r = session(bank.store)
    said = put(bank, r.session_id, 1, "labrador", model="whisper-tiny.en", observed_at=1.0)
    put(bank, r.session_id, 2, "dog car garden", kind=EntryKind.REPLY, model="gemma-4-31b-it-qat-q4_0.gguf")
    assert bank.recall("puppy")[0].id == said.entry_id


def test_recall_works_by_words_when_the_embedder_is_down(bank):
    r = session(bank.store)
    put(bank, r.session_id, 1, "We adopted a labrador named Biscuit")
    bank.text.down = True
    assert bank.recall("Biscuit the labrador")[0].text.endswith("Biscuit")


def test_what_was_erased_is_never_recalled_but_what_is_old_is(bank):
    r = session(bank.store)
    put(bank, r.session_id, 1, "We adopted a labrador", committed_at=1.0)
    bank.store.archive_before(r.session_id, 10.0)
    assert len(bank.recall("puppy")) == 1                       # retention: out of the prompt, still remembered
    put(bank, r.session_id, 2, "The birthday cake is in the fridge")
    bank.store.clear(r.session_id)
    assert bank.recall("puppy") == [] and bank.recall("cake") == []
    late = put(bank, r.session_id, 3, "roses in the garden")
    assert [m.id for m in bank.recall("roses")] == [late.entry_id]


def test_failed_replies_and_other_embedders_do_not_surface(bank):
    r = session(bank.store)
    put(bank, r.session_id, 1, "labrador", kind=EntryKind.REPLY, status=EntryStatus.FAILED)
    put(bank, r.session_id, 2, "a fine labrador")
    assert len(bank.recall("puppy")) == 1
    bank.text.model = "another-embedder"
    assert bank.recall("puppy") == []                           # vectors of one model are not compared with another's
    assert bank.backfill()["entries"] >= 1 and len(bank.recall("puppy")) == 1


def test_trusted_sources_rank_first_and_disputed_ones_sink(bank):
    r = session(bank.store)
    # the trusted one is older and has the later id, so only trust can put it first
    high = put(bank, r.session_id, 1, "the dog is brown", kind=EntryKind.REPLY, model="gemma-4-31b-it-qat-q4_0.gguf",
               observed_at=1.0, entry_id="z" * 32)
    low = put(bank, r.session_id, 2, "the dog is brown", kind=EntryKind.REPLY, model="opus-312m-it.gguf", entry_id="a" * 32)
    assert [m.id for m in bank.recall("dog brown", k=2)] == [high.entry_id, low.entry_id]
    bank.review(high.entry_id, "disputed", reviewer_model="claude-opus-5-5")
    assert [m.id for m in bank.recall("dog brown", k=2)] == [low.entry_id, high.entry_id]


def test_recall_finds_a_needle_among_many(bank):
    r = session(bank.store)
    es = [entry(r.session_id, i, f"garden note {i} about roses") for i in range(1, 401)]
    for e in es:
        bank.store.append(e)
    bank.index_entries(es)
    needle = put(bank, r.session_id, 401, "We adopted a labrador")
    assert bank.recall("puppy", k=3)[0].id == needle.entry_id
    other = session(bank.store, persona="p9")
    mine = put(bank, other.session_id, 1, "garden roses here too")
    assert [m.id for m in bank.recall("roses garden", persona_id="p9")] == [mine.entry_id]   # the filter doesn't starve


# ------------------------------------------------------------------ documents and pictures
def test_documents_once_searchable_and_forgettable(bank):
    text = "Intro.\n\n" + "filler words here. " * 400 + "\n\nThe engine torque is 340 Nm.\n\n" + "more filler. " * 300
    d1 = bank.remember_document("manual.txt", text, "Andy")
    assert bank.remember_document("copy.txt", text) == d1
    hit = bank.recall("engine torque")[0]
    assert hit.source == "document" and hit.actor == "manual.txt" and "340 Nm" in hit.text and hit.line().count("document manual.txt")
    assert bank.forget_document(d1) == 1 and bank.recall("engine torque") == []


def test_document_survives_a_dead_embedder_and_is_backfilled(bank):
    bank.text.down = True
    bank.remember_document("dog.txt", "All about the labrador.")
    bank.text.down = False
    assert bank.recall("puppy") == []
    assert bank.backfill()["chunks"] == 1 and bank.recall("puppy")[0].actor == "dog.txt"
    assert bank.backfill() == {"entries": 0, "chunks": 0, "images": 0, "unspoken": 0}


def test_pictures_are_kept_found_and_forgotten(bank):
    r = session(bank.store)
    red, blue = picture((255, 0, 0)), picture((0, 0, 255))
    e1 = put(bank, r.session_id, 1, "a red card", kind=EntryKind.PERCEPTION, modality=Modality.IMAGE, model="gemma-4-E4B_q4_0-it.gguf")
    e2 = put(bank, r.session_id, 2, "a blue card", kind=EntryKind.PERCEPTION, modality=Modality.IMAGE)
    e3 = put(bank, r.session_id, 3, "the red card again", kind=EntryKind.PERCEPTION, modality=Modality.IMAGE)
    i1, i2 = bank.remember_image(red, e1.entry_id), bank.remember_image(blue, e2.entry_id)
    assert bank.remember_image(red, e3.entry_id) == i1
    got = bank.image(i1)
    assert got["bytes"] == red and (got["mime"], got["width"], got["height"]) == ("image/png", 20, 10)
    by_text, by_image = bank.find_images("red"), bank.find_images(blue)
    assert by_text[0]["image_id"] == i1 and by_text[0]["notes"] == ["a red card", "the red card again"]
    assert by_image[0]["image_id"] == i2 and by_image[0]["similarity"] > 0.99
    bank.store.clear(r.session_id)
    assert bank.find_images("red") == []
    assert bank.forget_session(r.session_id) == 1 and bank.image(i1) is None


# ------------------------------------------------------------------ migrations
def test_migrations_run_once_and_refuse_edited_files(bank, dsn, tmp_path, monkeypatch):
    import memory_bank.db as db
    assert db.migrate(dsn) == []
    f = tmp_path / "001_memory_bank.sql"
    f.write_text("SELECT 1")
    monkeypatch.setattr(db, "MIGRATIONS", tmp_path)
    with pytest.raises(RuntimeError, match="changed after it was applied"):
        db.migrate(dsn)


# ------------------------------------------------------------------ in the conversation
def test_conversation_remembers_across_devices_with_provenance(bank):
    gw = FakeGateway()
    gw.model_name = lambda media=False: "gemma-4-12b-it-qat-q4_0.gguf" if media else "gemma-4-E4B_q4_0-it.gguf"
    bank.store.current_model = gw.model_name
    indexer = BankIndexer(bank)
    reg = SessionRegistry(bank.store, gw, lambda p, c: SessionConfig(user_name="Andy", assistant_name="alba", recall_k=4), indexer=indexer)
    phone, _ = reg.open("default", "phone")
    list(phone.submit_text("We adopted a labrador", "Andy", {"modality": "speech", "heard_by": "whisper-tiny.en"}))
    phone.submit_image(picture((255, 0, 0)), "What is it?", "Andy")
    phone.submit_document("car.txt", "The engine torque is 340 Nm.", "Andy")
    assert indexer.wait_idle()
    by_kind = {e["kind"]: e["meta"].get("model") for e in phone.history(0, 50)}
    assert by_kind["UTTERANCE"] == "whisper-tiny.en" and by_kind["REPLY"] == "gemma-4-E4B_q4_0-it.gguf"
    assert by_kind["PERCEPTION"] == "gemma-4-12b-it-qat-q4_0.gguf"
    reg.close(phone.session_id)                                     # closing is not forgetting

    laptop, _ = reg.open("default", "laptop")
    list(laptop.submit_text("Tell me about the puppy", "Andy"))
    prompt = text_of(gw.requests[-1]["messages"][-1])
    assert "[long-term memory" in prompt and "We adopted a labrador" in prompt
    assert "whisper" not in prompt and "unreviewed" not in prompt         # kept in the database, not shown while it talks
    list(laptop.submit_text("engine torque?", "Andy"))
    assert "From the document car.txt: The engine torque is 340 Nm." in text_of(gw.requests[-1]["messages"][-1])
    assert len(bank.find_images("red")) == 1
    list(laptop.submit_text("quantum chromodynamics", "Andy"))
    assert "[long-term memory" not in text_of(gw.requests[-1]["messages"][-1])


def test_a_resumed_session_is_not_embedded_again(bank):
    gw, indexer = FakeGateway(), BankIndexer(bank)
    make = lambda: SessionRegistry(bank.store, gw, lambda p, c: SessionConfig(recall_k=0), indexer=indexer)  # noqa: E731
    s, _ = make().open("default", "pc")
    list(s.submit_text("We adopted a labrador", "Andy"))
    assert indexer.wait_idle()
    before = bank.text.calls
    again, resumed = make().open("default", "pc")
    assert resumed and indexer.wait_idle() and bank.text.calls == before and len(again.history(0, 10)) == 2


def test_a_broken_bank_never_breaks_a_reply(bank, monkeypatch):
    gw, indexer = FakeGateway(), BankIndexer(bank)
    reg = SessionRegistry(InMemoryConversationStore(), gw, lambda p, c: SessionConfig(recall_k=4), indexer=indexer)
    s, _ = reg.open("default", "pc")

    def boom(*a, **k):
        raise RuntimeError("database on fire")
    monkeypatch.setattr(bank, "recall", boom)
    monkeypatch.setattr(bank, "index_entries", boom)
    monkeypatch.setattr(bank, "remember_image", boom)
    events = list(s.submit_text("hello", "Andy"))
    assert events[-1]["type"] == "turn_committed"
    assert s.submit_image(picture((1, 2, 3)))["entry"]
    assert indexer.wait_idle() and indexer.errors >= 2


# ------------------------------------------------------------------ write-behind
@pytest.fixture()
def abank(dsn, tmp_path):
    b = MemoryBank(dsn, Text(), Vision(), journal=str(tmp_path / "journal.jsonl"))
    b.store.writer.retry_s = 0.1
    with b.db.tx() as c:
        c.execute("TRUNCATE memory.sessions, memory.documents, memory.images, memory.embedders CASCADE")
    yield b
    b.close()


class Outage:
    """Makes the writer's database unreachable without touching the server."""

    def __init__(self, bank, monkeypatch):
        import psycopg
        self.on, real = True, bank.store.writer.db.tx

        def tx():
            if self.on:
                raise psycopg.OperationalError("connection refused")
            return real()
        monkeypatch.setattr(bank.store.writer.db, "tx", tx)


def rows(bank, sid):
    with bank.db.tx() as c:
        return c.execute("SELECT seq, status, text FROM memory.entries WHERE session_id = %s ORDER BY seq", (sid,)).fetchall()


def test_async_store_contract(abank):
    test_store_contract(abank.store)


def test_writes_do_not_wait_for_a_slow_database(abank, monkeypatch):
    r = session(abank.store)
    assert abank.store.writer.flush()
    real = abank.store.apply
    monkeypatch.setattr(abank.store.writer, "apply", lambda c, op: (time.sleep(0.4), real(c, op)))
    start = time.time()
    for i in range(1, 6):
        abank.store.append(entry(r.session_id, i, f"m{i}"))
    assert time.time() - start < 0.3
    assert [e.text for e in abank.store.load_entries(r.session_id)] == ["m1", "m2", "m3", "m4", "m5"]   # reads see them


def test_callbacks_come_after_the_row_and_in_order(abank):
    r = session(abank.store)
    seen = []
    for i in range(1, 31):
        e = entry(r.session_id, i, f"m{i}")
        abank.store.append(e)
        abank.store.after_saved(e.entry_id, lambda err, i=i: seen.append((i, err, len(rows(abank, r.session_id)) >= i)))
    assert abank.store.writer.flush()
    end = time.time() + 5
    while len(seen) < 30 and time.time() < end:
        time.sleep(0.02)
    assert seen == [(i, None, True) for i in range(1, 31)]
    late = []
    abank.store.after_saved("nothing-pending", late.append)
    assert late == [None]


def test_an_outage_loses_nothing_and_keeps_order(abank, monkeypatch):
    r = session(abank.store)
    assert abank.store.writer.flush()
    out = Outage(abank, monkeypatch)
    e = entry(r.session_id, 1, "", kind=EntryKind.REPLY, status=EntryStatus.PENDING)
    abank.store.append(e)
    abank.store.update_status(r.session_id, e.entry_id, EntryStatus.COMMITTED, "final text", 5.0)
    assert not abank.store.writer.flush(0.4) and abank.store.writer.status()["down_since"]
    abank.store.read_timeout = 0.2
    with pytest.raises(ConversationError, match="StoreUnavailable"):
        abank.store.load_entries(r.session_id)
    out.on = False
    assert abank.store.writer.flush(5)
    assert [(x["status"], x["text"]) for x in rows(abank, r.session_id)] == [("COMMITTED", "final text")]
    assert abank.store.writer.status()["down_since"] is None and abank.store.writer.path.stat().st_size == 0


def test_a_broker_that_dies_during_an_outage_resumes(dsn, abank, tmp_path, monkeypatch):
    r = session(abank.store)
    assert abank.store.writer.flush()
    Outage(abank, monkeypatch)
    for i in (1, 2):
        abank.store.append(entry(r.session_id, i, f"labrador {i} \ud800\x00"))
    with open(abank.store.writer.path, "a") as f:
        f.write('{"op":"append","half')                       # the crash cut a line
    assert not abank.store.writer.close(0.2)
    again = MemoryBank(dsn, Text(), Vision(), journal=str(tmp_path / "journal.jsonl"))
    try:
        assert again.store.writer.flush(5) and [x["seq"] for x in rows(again, r.session_id)] == [1, 2]
        indexer = BankIndexer(again)                          # the replayed entries get their vectors at start
        assert indexer.wait_idle() and len(again.recall("puppy")) == 2
    finally:
        again.close()


def test_replaying_everything_changes_nothing(abank):
    ops = []
    real = abank.store.writer.submit
    abank.store.writer.submit = lambda op, cb=None: (ops.append(op), real(op, cb))
    r = session(abank.store)
    for i in (1, 2, 3):
        abank.store.append(entry(r.session_id, i, f"m{i}", committed_at=float(i)))
    abank.store.archive_before(r.session_id, 2.0)
    abank.store.clear(r.session_id)
    abank.store.append(entry(r.session_id, 4, "after the clear"))
    assert abank.store.writer.flush()
    with abank.db.tx() as c:
        q = "SELECT entry_id, seq, text, status, archive_reason FROM memory.entries ORDER BY seq"
        before = c.execute(q).fetchall()
        for op in ops:
            abank.store.apply(c, op)
        assert c.execute(q).fetchall() == before
    assert [x["archive_reason"] for x in before] == ["cleared", "cleared", "cleared", None]


def test_one_bad_write_does_not_block_the_others(abank):
    r = session(abank.store)
    errors = []
    bad = entry("no-such-session", 1, "orphan")
    abank.store.append(entry(r.session_id, 1, "before"))
    abank.store.append(bad)
    abank.store.after_saved(bad.entry_id, errors.append)
    abank.store.append(entry(r.session_id, 2, "after"))
    assert abank.store.writer.flush() and [x["text"] for x in rows(abank, r.session_id)] == ["before", "after"]
    end = time.time() + 5
    while not errors and time.time() < end:
        time.sleep(0.02)
    assert "ForeignKeyViolation" in type(errors[0]).__name__ and "orphan" in abank.store.writer.rejected.read_text()


def test_one_journal_has_one_broker(dsn, abank, tmp_path):
    with pytest.raises(RuntimeError, match="another broker"):
        MemoryBank(dsn, journal=str(tmp_path / "journal.jsonl"))


def test_the_whole_conversation_through_the_async_bank(abank):
    test_conversation_remembers_across_devices_with_provenance(abank)


def test_a_conversation_goes_on_while_the_database_is_down(abank, monkeypatch):
    gw, indexer = FakeGateway(), BankIndexer(abank)
    reg = SessionRegistry(abank.store, gw, lambda p, c: SessionConfig(recall_k=0), indexer=indexer)
    s, _ = reg.open("default", "pc")
    assert indexer.wait_idle()
    out = Outage(abank, monkeypatch)
    events = list(s.submit_text("We adopted a labrador", "Andy"))
    assert events[-1]["type"] == "turn_committed"
    assert s.clear() == 2
    list(s.submit_text("roses in the garden", "Andy"))
    out.on = False
    assert abank.store.writer.flush(5) and indexer.wait_idle()
    assert abank.recall("puppy") == [] and len(abank.recall("roses")) >= 1


# ------------------------------------------------------------------ barge-in
REST = "The labrador is brown and sleeps in the hall."


def cut(b, reply="The garden is nice. " + REST, persona="default", client="pc", recall_k=4):
    gw, indexer = FakeGateway(reply=reply), BankIndexer(b)
    reg = SessionRegistry(b.store, gw, lambda p, c: SessionConfig(user_name="Andy", assistant_name="alba", recall_k=recall_k), indexer=indexer)
    s, _ = reg.open(persona, client)
    turn = list(s.submit_text("hello", "Andy"))[0]["turn_id"]
    s.interrupt(turn, "The garden is nice.")
    assert indexer.wait_idle()
    return s, gw, indexer, reg, turn


def flags(b):
    if b.store.writer:
        assert b.store.writer.flush()
    with b.db.tx() as c:
        return c.execute("SELECT spoken, unspoken, was_revisited, revisited_by, client_id FROM memory.interrupted ORDER BY at").fetchall()


@pytest.mark.parametrize("kind", ["bank", "abank"])
def test_interrupted_speech_is_kept_apart_from_what_was_said(kind, request):
    b = request.getfixturevalue(kind)
    s, _, indexer, _, turn = cut(b, recall_k=0)
    [m] = [x for x in b.recall("puppy") if x.source != "document"]
    assert m.source == "unspoken" and m.text == REST and "nobody has heard" in m.line()
    assert [x.text for x in b.recall("roses") if x.source == "entry"] == ["The garden is nice."]
    [f] = flags(b)
    assert (f["spoken"], f["unspoken"], f["was_revisited"], f["revisited_by"]) == ("The garden is nice.", REST, False, None)
    s.interrupt(turn, "")                                       # nothing was said at all: everything is unspoken
    assert indexer.wait_idle()
    assert [x.source for x in b.recall("roses")] == ["unspoken"] and flags(b)[0]["unspoken"].startswith("The garden")


@pytest.mark.parametrize("kind", ["bank", "abank"])
def test_revisited_in_the_same_conversation(kind, request):
    b = request.getfixturevalue(kind)
    s, gw, indexer, _, _ = cut(b)
    gw.reply = "As I was saying: " + REST
    list(s.submit_text("what were you saying?", "Andy"))
    assert indexer.wait_idle()
    reply = [e for e in s.history(0, 50) if e["kind"] == "REPLY"][-1]
    [f] = flags(b)
    assert f["was_revisited"] is True and f["revisited_by"] == reply["entry_id"] and f["spoken"] == "The garden is nice."
    assert "unspoken" not in [m.source for m in b.recall("puppy")] and b.latest_unspoken() is None


@pytest.mark.parametrize("question", ["what were you saying before I cut you off?", "tell me about the puppy"])
@pytest.mark.parametrize("kind", ["bank", "abank"])
def test_revisited_from_another_device_by_asking_or_by_topic(kind, question, request):
    b = request.getfixturevalue(kind)
    _, gw, indexer, reg, _ = cut(b, client="phone")
    laptop, _ = reg.open("default", "laptop")
    gw.reply = REST
    list(laptop.submit_text(question, "Andy"))
    seen = text_of(gw.requests[-1]["messages"][-1])
    assert "was interrupted here, and nobody has heard the rest" in seen and REST in seen
    [f] = flags(b)
    assert f["was_revisited"] is True and f["client_id"] == "phone"


def test_other_topics_do_not_bring_it_up(bank):
    _, gw, _, reg, _ = cut(bank, client="phone")
    laptop, _ = reg.open("default", "laptop")
    list(laptop.submit_text("quantum chromodynamics", "Andy"))
    assert "nobody has heard" not in text_of(gw.requests[-1]["messages"][-1]) and flags(bank)[0]["was_revisited"] is False


def test_the_same_rest_is_not_offered_twice(bank):
    s, gw, _, _, _ = cut(bank)
    list(s.submit_text("tell me about the puppy labrador", "Andy"))
    seen = text_of(gw.requests[-1]["messages"][-1])
    assert seen.count(REST) == 1


def test_scope_and_erase(bank):
    s, _, _, _, _ = cut(bank, persona="p1")
    assert bank.latest_unspoken("p1").text == REST and bank.latest_unspoken("p2") is None
    assert bank.recall("puppy", persona_id="p2") == []
    s.clear()
    assert bank.latest_unspoken() is None and bank.recall("puppy") == [] and flags(bank) == []


def test_unspoken_is_backfilled(bank):
    bank.text.down = True
    cut(bank, recall_k=0)
    bank.text.down = False
    assert [m.source for m in bank.recall("puppy")] == []
    assert bank.backfill()["unspoken"] == 1 and [m.source for m in bank.recall("puppy")] == ["unspoken"]
    assert bank.backfill()["unspoken"] == 0


def test_cut_off_before_a_word_was_heard_while_still_writing(bank):
    gw, indexer = FakeGateway(reply="The labrador sleeps. Nothing else to say here at all.", delay=0.02), BankIndexer(bank)
    s, _ = SessionRegistry(bank.store, gw, lambda p, c: SessionConfig(recall_k=0), indexer=indexer).open("default", "pc")
    for ev in s.submit_text("hello", "Andy"):
        if ev["type"] == "sentence":
            s.interrupt(ev["turn_id"], "")
    assert indexer.wait_idle()
    assert [m.source for m in bank.recall("puppy")] == ["unspoken"] and flags(bank)[0]["spoken"] == ""


def test_ordinary_replies_have_no_flag(bank):
    r = session(bank.store)
    put(bank, r.session_id, 1, "hello", kind=EntryKind.REPLY)
    with bank.db.tx() as c:
        row = c.execute("SELECT unspoken, was_revisited FROM memory.entries").fetchone()
    assert (row["unspoken"], row["was_revisited"]) == ("", None)


def test_it_is_not_shown_its_own_replies_unless_someone_checked_them(bank):
    r = session(bank.store)
    said = put(bank, r.session_id, 1, "the labrador is ours")
    own = put(bank, r.session_id, 2, "[now 2026-11-30 04:45 EST] the labrador is cute", kind=EntryKind.REPLY, model="gemma-4-E4B_q4_0-it.gguf")
    put(bank, r.session_id, 3, "a labrador on the couch", kind=EntryKind.PERCEPTION, modality=Modality.VIDEO)
    recall = BankIndexer(bank).recall_memories
    assert [m.id for m in recall("other", "default", "puppy", 4, set(), 0.35)] == [said.entry_id]
    bank.review(own.entry_id, "confirmed", reviewed_by="Andy")
    found = {m.id: m for m in recall("other", "default", "puppy", 4, set(), 0.35)}
    assert set(found) == {said.entry_id, own.entry_id} and "[now" not in found[own.entry_id].prompt_line()
    assert len(bank.recall("puppy")) == 3                       # reviewing still sees everything


def test_a_document_too_big_to_read_at_once_is_still_searchable(bank):
    gw, indexer = FakeGateway(), BankIndexer(bank)
    gw.add_document = lambda name, text: {"accepted": False, "file_tokens": 99999, "message": "Rejected"}
    s, _ = SessionRegistry(bank.store, gw, lambda p, c: SessionConfig(recall_k=4), indexer=indexer).open("default", "pc")
    out = s.submit_document("thinkpad.spec", "filler. " * 900 + "The engine torque is 340 Nm.", "Andy")
    assert out["remembered"] and out["entry"] and indexer.wait_idle()
    list(s.submit_text("engine torque?", "Andy"))
    assert "From the document thinkpad.spec" in text_of(gw.requests[-1]["messages"][-1])
