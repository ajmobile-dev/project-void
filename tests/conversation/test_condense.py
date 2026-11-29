"""Condenser: oversized input and instructions are streamlined map-reduce style (Andy, 2026-11-28)."""

from conftest import FakeGateway, drain, text_of

from conversation.condense import Condenser, must_keep, split_chunks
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
            chunk = messages[1]["content"].split("<text>\n")[1].split("\n</text>")[0]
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
            return messages[1]["content"] * 2                              # never shorter
    out, info = Condenser(Stubborn()).fit("word " * 4000, 300)
    assert info["truncated"] and "was cut to fit the context window" in out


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


def test_condensing_starts_at_the_configured_fraction_not_below():
    g = ShrinkingGateway(n_ctx=2000)
    drain(make(g).submit_text("word " * 760, "Andy"))                   # 950 tokens: 47.5% of 2,000
    assert g.condense_calls == []
    drain(make(g).submit_text("word " * 840, "Andy"))                   # 1,050 tokens: 52.5%
    assert g.condense_calls


def test_the_request_at_the_end_is_kept_and_never_sent_for_rewriting():
    g = ShrinkingGateway(n_ctx=2000)
    ask = "Using the rules above, how many credits? Reply with the number only."
    text = "Intro for the team.\n\n" + "\n\n".join(paragraph(i) for i in range(30)) + "\n\n" + ask
    out, info = Condenser(g).fit(text, 800)
    assert out.startswith("Intro for the team.") and out.endswith(ask) and info["to_tokens"] <= 800
    assert all(ask not in user for _, user in g.condense_calls)


def test_a_rewrite_that_loses_details_is_rejected():
    """The live failure: the model answered a piece instead of condensing it."""
    class Answers(ShrinkingGateway):
        def complete(self, messages, max_new_tokens, slot_key, sampling, timeout=120.0):
            super().complete(messages, max_new_tokens, slot_key, sampling, timeout)
            return "No rule provided for quartz account."
    text = "Hi.\n\n" + "\n\n".join(f"Send {137 + i * 11} credits to desk D-{i}. " + "Please be careful. " * 14 for i in range(30)) + "\n\nBye."
    out, info = Condenser(Answers(n_ctx=8192)).fit(text, 2000)
    assert "No rule provided" not in out and info["kept_as_written"] > 0 and info["truncated"]
    assert out.endswith("Bye.") and info["to_tokens"] <= 2100


def test_must_keep_finds_the_details():
    found = must_keep('Rule 3: send 1,250 credits at 14:30 to ORANGE-12, see https://x.io/a and `run_me` or "blue door" in my_file.txt')
    assert {"1,250", "14:30", "ORANGE-12", "https://x.io/a", "run_me", "blue door", "my_file.txt"} <= found and "3" not in found


def test_one_long_paragraph_keeps_its_ending():
    g = ShrinkingGateway(n_ctx=2000)
    out, info = Condenser(g).fit("This is filler text for the test. " * 400 + "What is the code word?", 600)
    assert out.endswith("What is the code word?") and info["to_tokens"] <= 620
