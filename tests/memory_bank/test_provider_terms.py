"""Migration 004: which entries may be used to train a model."""

import psycopg
import pytest
from test_memory_bank import bank, dsn, entry, session                       # noqa: F401  (fixtures)

from conversation.model import EntryKind, EntryStatus, Modality

GEMMA, CLAUDE, NEW = "gemma-4-e4b-it-q4_0.gguf", "claude-opus-5-5", "grok-9-large"


def check(bank):
    with bank.db.tx() as c:
        return {r["text"]: (r["trainable"], r["reason"]) for r in c.execute("SELECT text, trainable, reason FROM memory.training_check")}


def test_only_what_is_known_to_be_allowed_is_trainable(bank):
    sid = session(bank.store).session_id
    R = EntryKind.REPLY
    for i, e in enumerate([
            entry(sid, 1, "mine"), entry(sid, 2, "heard", model="whisper-tiny.en"), entry(sid, 3, "gemma", kind=R, model=GEMMA),
            entry(sid, 4, "claude", kind=R, model=CLAUDE), entry(sid, 5, "grok", kind=R, model=NEW), entry(sid, 6, "nobody", kind=R),
            entry(sid, 7, "seen", kind=EntryKind.PERCEPTION, modality=Modality.IMAGE, model=GEMMA),
            entry(sid, 8, "summary", kind=EntryKind.PERCEPTION, modality=Modality.DOCUMENT, model=GEMMA),
            entry(sid, 9, "file", kind=EntryKind.DOCUMENT, modality=Modality.DOCUMENT), entry(sid, 10, "note", kind=EntryKind.NOTICE),
            entry(sid, 11, "broken", kind=R, model=GEMMA, status=EntryStatus.FAILED),
            entry(sid, 12, "cut", kind=R, model=GEMMA, status=EntryStatus.INTERRUPTED), entry(sid, 13, "  ", kind=R, model=GEMMA)]):
        bank.store.append(e)
    got = check(bank)
    assert {t for t, (ok, _) in got.items() if ok} == {"mine", "heard", "gemma", "seen", "cut"}
    assert all(reason for ok, reason in got.values() if not ok) and len(got) == 13
    assert "terms not recorded" in got["grok"][1] and "terms not recorded" in got["claude"][1]
    bank.store.clear(sid)
    assert not any(ok for ok, _ in check(bank).values())


@pytest.mark.parametrize("provider, service, allowed", [
    ("anthropic", "API (commercial)", False), ("openai", "API and business (services agreement)", False), ("google", "Gemini API", False),
    ("google", "Gemini and other Google services (consumer)", False), ("xai", "Grok (consumer)", False),
    ("google", "Gemma before 4 (Gemma terms)", False), ("google", "Gemma 4 (open weights)", True)])
def test_the_rule_of_the_linked_terms_decides(bank, provider, service, allowed):
    sid = session(bank.store).session_id
    bank.store.append(entry(sid, 1, "x", kind=EntryKind.REPLY, model=NEW))
    with bank.db.tx() as c:
        n = c.execute("UPDATE memory.models SET terms_id = (SELECT terms_id FROM memory.provider_terms WHERE provider = %s AND service = %s) "
                      "WHERE name = %s", (provider, service, NEW)).rowcount
        assert n == 1 and c.execute("SELECT terms_id FROM memory.models WHERE name = %s", (NEW,)).fetchone()["terms_id"]
    try:
        assert check(bank)["x"][0] is allowed
    finally:
        with bank.db.tx() as c:
            c.execute("UPDATE memory.models SET terms_id = NULL WHERE name = %s", (NEW,))


def test_new_gemma_4_files_get_their_terms_and_other_families_do_not(bank):
    with bank.db.tx() as c:
        for n, f in (("gemma-4-99b-it-q2_0", "gemma-4"), ("gemma-3-4b-it", "gemma-3"), ("mystery", "")):
            c.execute("INSERT INTO memory.models (name, family) VALUES (%s, %s) ON CONFLICT DO NOTHING", (n, f))
        got = {r["name"]: r["training_rule"] for r in c.execute("SELECT name, training_rule FROM memory.models LEFT JOIN memory.provider_terms USING (terms_id)")}
    assert got["gemma-4-99b-it-q2_0"] == "allowed" and got["gemma-3-4b-it"] is None and got["mystery"] is None


def test_nothing_is_allowed_without_having_been_read(bank):
    with pytest.raises(psycopg.errors.CheckViolation), bank.db.tx() as c:
        c.execute("UPDATE memory.provider_terms SET training_rule = 'allowed' WHERE provider = 'xai'")


def test_pairs_hold_only_allowed_finished_replies(bank):
    sid, R = session(bank.store).session_id, EntryKind.REPLY
    for e in [entry(sid, 1, "q1", turn_id="a"), entry(sid, 2, "a1", kind=R, model=GEMMA, turn_id="a"),
              entry(sid, 3, "q2", turn_id="b"), entry(sid, 4, "a2", kind=R, model=NEW, turn_id="b"),
              entry(sid, 5, "q3", turn_id="c"), entry(sid, 6, "a3", kind=R, model=GEMMA, turn_id="c", status=EntryStatus.INTERRUPTED),
              entry(sid, 7, "q4"), entry(sid, 8, "a4", kind=R, model=GEMMA)]:
        bank.store.append(e)
    with bank.db.tx() as c:
        got = [(r["prompt"], r["response"]) for r in c.execute("SELECT prompt, response FROM memory.training_pairs")]
    assert got == [("q1", "a1")]
