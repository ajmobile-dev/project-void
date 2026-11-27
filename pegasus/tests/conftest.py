"""Test setup: package root on sys.path, data root in a temp directory.

The tests need only the standard library, Pyro5 and pytest. Anything that
needs torch, transformers, datasets, psycopg2 or audio libraries is tested
through injected fakes or skipped when the library is absent.
"""

from __future__ import annotations

import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def data_root(tmp_path, monkeypatch):
    import os

    for name in list(os.environ):  # host settings must not leak into tests
        if name.startswith(("PEGASUS_", "BECK_")):
            monkeypatch.delenv(name, raising=False)
    root = tmp_path / "data"
    root.mkdir()
    monkeypatch.setenv("BECK_DATA_ROOT", str(root))
    return root


class FakeTokenizer:
    """Whitespace tokenizer with the call signature of a HF fast tokenizer."""

    vocab: dict[str, int] = {}

    def _ids(self, text: str, add_special_tokens: bool) -> list[int]:
        ids = [self.vocab.setdefault(w, len(self.vocab) + 10) for w in text.split()]
        return ([1] + ids + [2]) if add_special_tokens else ids

    def __call__(self, texts, add_special_tokens=True, **kwargs):
        if isinstance(texts, str):
            return {"input_ids": self._ids(texts, add_special_tokens)}
        return {"input_ids": [self._ids(t, add_special_tokens) for t in texts]}


class FakeEmbedder:
    """Deterministic bag-of-words embedding over a fixed vocabulary."""

    WORDS = ["ggma", "andy", "code", "weather", "rain", "sun", "model", "token", "pyro", "postgres"]
    dimension = len(WORDS)

    def encode(self, texts):
        out = []
        for t in texts:
            words = t.lower().replace("?", " ").replace(".", " ").split()
            out.append([float(words.count(w)) for w in self.WORDS])
        return out


class FakeGenerator:
    def __init__(self):
        self.calls = []

    def chat(self, messages, **kwargs):
        self.calls.append((messages, kwargs))
        return {"text": "stub answer"}


@pytest.fixture
def fake_tokenizer():
    return FakeTokenizer()


@pytest.fixture
def fake_embedder():
    return FakeEmbedder()


@pytest.fixture
def fake_generator():
    return FakeGenerator()
