"""Condenser: oversized input and instructions are streamlined map-reduce style (Andy, 2026-11-28)."""

from conftest import FakeGateway, drain, text_of

from conversation.condense import Condenser, split_chunks
from conversation.model import SessionConfig, SessionRecord
from conversation.session import ConversationSession
from conversation.store import InMemoryConversationStore


class ShrinkingGateway(FakeGateway):
    """complete() 'condenses' each paragraph to its first sentence; records which prompts were used."""

    def __init__(self, n_ctx=2000, **kw):
        super().__init__(**kw)
        self.n_ctx = n_ctx
        self.condense_calls = []

    def complete(self, messages, max_new_tokens, slot_key, sampling, timeout=120.0):
        if slot_key == "condense":
            self.condense_calls.append((messages[0]["content"], messages[1]["content"]))
            chunk = messages[1]["content"]
            return "\n\n".join(par.split(". ")[0].strip().rstrip(".") + "." for par in chunk.split("\n\n") if par.strip())
        return super().complete(messages, max_new_tokens, slot_key, sampling, timeout)


def paragraph(i):
    return (f"Rule {i}: always answer in English. " + "This sentence only repeats the rule above. " * 12).strip()


def test_split_chunks_respects_the_limit():
    count = lambda t: max(1, len(t) // 4)
    text = "\n\n".join(paragraph(i) for i in range(10))
    chunks = split_chunks(text, 200, count)
    assert len(chunks) > 1 and all(count(c) <= 200 for c in chunks)
    assert "Rule 0" in chunks[0] and "Rule 9" in chunks[-1]


def test_fit_map_reduces_until_it_fits():
    g = ShrinkingGateway(n_ctx=2000)
    c = Condenser(g)
    text = "\n\n".join(paragraph(i) for i in range(30))
    out, info = c.fit(text, 400, mode="instructions")
    assert info["from_tokens"] > 400 >= info["to_tokens"] and not info["truncated"]
    assert all(f"Rule {i}" in out for i in range(30))                 # every rule survived
    assert g.condense_calls and "streamline instructions" in g.condense_calls[0][0]


def test_fit_leaves_small_text_alone():
    g = ShrinkingGateway()
    assert Condenser(g).fit("short", 100) == ("short", {})
    assert g.condense_calls == []


def test_fit_truncates_with_a_marker_when_the_model_cannot_shrink_it():
    class Stubborn(ShrinkingGateway):
        def complete(self, messages, max_new_tokens, slot_key, sampling, timeout=120.0):
            return messages[1]["content"]                                  # no progress
    out, info = Condenser(Stubborn()).fit("word " * 4000, 300)
    assert info["truncated"] and out.endswith("[... condensed text cut to fit the context window]")


def make(g, **cfg):
    store = InMemoryConversationStore()
    rec = SessionRecord("s1", "default", "t", SessionConfig(**cfg))
    store.create_session(rec)
    return ConversationSession(rec, store, g)


def test_oversized_message_is_condensed_for_the_prompt_but_kept_in_history():
    g = ShrinkingGateway(n_ctx=2000)
    s = make(g)
    big = "\n\n".join(paragraph(i) for i in range(20))                  # ~2,500 tokens > 50% of 2,000
    drain(s.submit_text(big, "Andy"))
    prompt_last = text_of(g.last()["messages"][-1])
    assert "Rule 19" in prompt_last and prompt_last.count("only repeats") < big.count("only repeats")
    utt = [e for e in s.history() if e["kind"] == "UTTERANCE"][0]
    assert utt["text"] == big                                            # the timeline keeps the original
    assert utt["meta"]["condensed"]["from_tokens"] > utt["meta"]["condensed"]["to_tokens"]
    assert "condense one part of a long message from Andy" in g.condense_calls[0][0]


def test_oversized_persona_is_condensed_once_and_cached():
    g = ShrinkingGateway(n_ctx=2000)
    s = make(g, instructions="\n\n".join(paragraph(i) for i in range(15)))
    drain(s.submit_text("hi", "Andy"))
    first = g.last()["messages"][0]["content"]
    calls = len(g.condense_calls)
    drain(s.submit_text("again", "Andy"))
    assert g.last()["messages"][0]["content"] == first                  # same prefix: prompt cache still works
    assert len(g.condense_calls) == calls                                # condensed only once
    assert all(f"Rule {i}" in first for i in range(15))


def test_condensing_can_be_switched_off():
    g = ShrinkingGateway(n_ctx=2000)
    s = make(g, condense_input_fraction=0, condense_persona_fraction=0)
    drain(s.submit_text("\n\n".join(paragraph(i) for i in range(20)), "Andy"))
    assert g.condense_calls == []
