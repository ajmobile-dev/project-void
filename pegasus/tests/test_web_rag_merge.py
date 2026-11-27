"""Web safety and web-to-RAG ingestion from the merge (Luther, 2026-11-27). No network, no ML libraries."""

from __future__ import annotations

import sys
import types

import pytest

from pegasus.llm_database_stuff.rag_service import RagService
from pegasus.llm_database_stuff.vector_stores import MemoryVectorStore
from pegasus.utilities import web_utils
from pegasus.utilities.web_utils import WebUtils, html_to_text, safe_get


class FakeResponse:
    def __init__(self, url, status=200, text="", headers=None):
        self.url, self.status_code, self.text = url, status, text
        self.headers = headers or {}
        self.is_redirect = status in (301, 302, 303, 307, 308)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def close(self):
        pass


@pytest.fixture
def fake_requests(monkeypatch):
    """Install a fake 'requests' module whose get() serves a routing table."""
    routes: dict[str, FakeResponse] = {}
    calls: list[tuple[str, dict]] = []

    def get(url, timeout=None, stream=False, headers=None, allow_redirects=True):
        assert allow_redirects is False, "safe_get must follow redirects itself"
        calls.append((url, dict(headers or {})))
        return routes[url]

    monkeypatch.setitem(sys.modules, "requests", types.SimpleNamespace(get=get))
    monkeypatch.setenv("PEGASUS_WEB_ALLOWLIST", "good.example,cdn.good.example")
    return routes, calls


def test_html_to_text_drops_scripts_and_keeps_title():
    title, text = html_to_text("<html><head><title> My  Page </title><style>p{}</style></head><body>"
                               "<script>alert(1)</script><h1>Hello</h1><p>One &amp; two</p><div>three</div></body>")
    assert title == "My Page"
    assert text == "Hello\n\nOne & two\n\nthree"


def test_redirect_to_unlisted_host_is_refused(fake_requests):
    routes, _ = fake_requests
    routes["https://good.example/a"] = FakeResponse("https://good.example/a", 302,
                                                    headers={"Location": "https://evil.example/steal"})
    with pytest.raises(PermissionError, match="url_not_allowed"):
        safe_get("https://good.example/a")


def test_redirect_within_allowlist_strips_credentials_across_hosts(fake_requests):
    routes, calls = fake_requests
    routes["https://good.example/f"] = FakeResponse("https://good.example/f", 302,
                                                    headers={"Location": "https://cdn.good.example/blob"})
    routes["https://cdn.good.example/blob"] = FakeResponse("https://cdn.good.example/blob", 200, "data")
    resp = safe_get("https://good.example/f", headers={"Authorization": "Bearer t", "X-Other": "1"})
    assert resp.text == "data"
    assert calls[0][1]["Authorization"] == "Bearer t"
    assert "Authorization" not in calls[1][1] and calls[1][1]["X-Other"] == "1"


def test_redirect_loops_are_bounded(fake_requests):
    routes, _ = fake_requests
    routes["https://good.example/loop"] = FakeResponse("https://good.example/loop", 301,
                                                       headers={"Location": "/loop"})
    with pytest.raises(PermissionError, match="redirects"):
        safe_get("https://good.example/loop")


def test_fetch_clean_text(fake_requests):
    routes, _ = fake_requests
    routes["https://good.example/p"] = FakeResponse("https://good.example/p", 200,
                                                    "<title>T</title><p>Body text</p><script>x()</script>",
                                                    {"Content-Type": "text/html"})
    page = WebUtils().fetch_clean_text("https://good.example/p")
    assert page["title"] == "T" and "Body text" in page["text"] and "x()" not in page["text"]
    with pytest.raises(PermissionError):
        WebUtils().fetch_clean_text("https://elsewhere.example/")


def test_ingest_url_to_knowledge_base(fake_embedder, fake_generator):
    class FakeWeb:
        def fetch_clean_text(self, url, max_chars):
            return {"url": url, "final_url": url, "title": "Weather notes", "chars": 60, "truncated": False,
                    "text": "Rain is expected in the morning. Sun returns in the afternoon for Andy."}

    rag = RagService(store="memory", embedder=fake_embedder, generator=fake_generator, web=FakeWeb())
    added = rag.ingest_url("https://good.example/w", chunk_size=40, chunk_overlap=5)
    assert added["title"] == "Weather notes" and added["added"] >= 2
    hits = rag.query("rain?", k=1)
    assert "Rain" in hits["matches"][0]["content"] and hits["context"] == hits["matches"][0]["content"]
    assert hits["matches"][0]["metadata"]["source"] == "https://good.example/w"


def test_memory_index_round_trip(fake_embedder, data_root):
    rag = RagService(store="memory", embedder=fake_embedder)
    rag.add_texts(["andy writes code", "the weather is rain"], [{"n": 1}, {"n": 2}])
    saved = rag.save_index("kb/index.json")
    assert saved["passages"] == 2 and (data_root / "kb" / "index.json").exists()
    fresh = RagService(store="memory", embedder=fake_embedder)
    assert fresh.load_index("kb/index.json")["passages"] == 2
    assert fresh.search("rain weather", 1)[0]["metadata"] == {"n": 2}
    bad = data_root / "kb" / "bad.json"
    bad.write_text('{"format": "pickle"}')
    with pytest.raises(ValueError):
        fresh.load_index("kb/bad.json")
    with pytest.raises(PermissionError):
        fresh.load_index("/etc/passwd")


def test_add_files_reports_errors_per_file(fake_embedder, data_root):
    (data_root / "docs").mkdir()
    (data_root / "docs" / "a.txt").write_text("andy model token")
    (data_root / "docs" / "b.txt").write_text("   ")
    out = RagService(store="memory", embedder=fake_embedder).add_files("docs", "*.txt")
    assert out["files"] == 1 and out["chunks_added"] == 1 and len(out["errors"]) == 1


def test_memory_store_ids_and_clear():
    store = MemoryVectorStore()
    assert store.add(["a", "b"], [[1.0, 0.0], [0.0, 1.0]]) == [1, 2]
    assert store.search([0.0, 1.0], 1)[0]["content"] == "b"
    assert store.clear() == 2 and store.count() == 0


def test_default_allowlist_includes_hf_cdn(monkeypatch):
    monkeypatch.delenv("PEGASUS_WEB_ALLOWLIST", raising=False)
    monkeypatch.delenv("BECK_WEB_ALLOWLIST", raising=False)
    assert web_utils.check_url("https://cas-bridge.xethub.hf.co/x")
