import pytest

from pegasus.llm_database_stuff.embeddings import chunk_text
from pegasus.llm_database_stuff.rag_service import RagService
from pegasus.llm_database_stuff.sql_batch import SqlBatchService, batch_script, batch_statement
from pegasus.llm_database_stuff.vector_stores import MemoryVectorStore, PgVectorStore, vector_literal


def test_memory_store_ranks_by_cosine():
    store = MemoryVectorStore()
    store.add(["sun", "rain", "both"], [[1, 0], [0, 1], [1, 1]])
    hits = store.search([1, 0.1], k=2)
    assert [h["content"] for h in hits] == ["sun", "both"]
    assert store.clear() == 3 and store.count() == 0


def test_rag_service_retrieves_and_prompts(fake_embedder, fake_generator):
    rag = RagService(store="memory", embedder=fake_embedder, generator=fake_generator)
    rag.add_texts(["GGMA is new code that Andy has been working on.", "Rain and sun in the weather."])
    hits = rag.search("What is GGMA?", k=1)
    assert "GGMA" in hits[0]["content"]
    out = rag.ask("What is GGMA?", k=1)
    assert out["answer"] == "stub answer" and out["sources"][0]["content"].startswith("GGMA")
    messages, kwargs = fake_generator.calls[0]
    assert "GGMA is new code" in messages[0]["content"] and kwargs["backend"] == "local"
    assert rag.count() == 2 and rag.clear() == 2


def test_rag_add_file_chunks(data_root, fake_embedder, fake_generator):
    (data_root / "doc.txt").write_text("token " * 400)
    rag = RagService(store="memory", embedder=fake_embedder, generator=fake_generator)
    out = rag.add_file("doc.txt", chunk_size=500, chunk_overlap=50)
    assert out["added"] > 1


def test_chunk_text_overlap_and_bounds():
    chunks = chunk_text("word " * 300, chunk_size=100, overlap=20)
    assert all(len(c) <= 100 for c in chunks) and len(chunks) > 10
    with pytest.raises(ValueError):
        chunk_text("x", 10, 10)


def test_pgvector_sql_is_parameterised_and_validated():
    store = PgVectorStore(384, table="llm_384_documents", schema="root", dsn="")
    ddl = store.schema_sql()
    assert ddl[0] == "CREATE EXTENSION IF NOT EXISTS vector"
    assert "vector(384)" in ddl[2] and "vector_cosine_ops" in ddl[3]
    assert vector_literal([0.5, 1]) == "[0.5,1.0]"
    with pytest.raises(ValueError):
        PgVectorStore(384, table="docs; drop table x")


def test_sql_batches_cover_every_row():
    lines = batch_script("root.text_dataset_ext", "root.text_dataset", total_rows=1_250_000, batch_size=500_000)
    stmts = [s for s in lines if s != "COMMIT;"]
    assert len(stmts) == 3 and stmts[-1].endswith("OFFSET 1000000 LIMIT 250000;")
    assert lines[-1] == "COMMIT;"
    ora = batch_statement("root.a", "root.b", ["text"], 0, 10, dialect="oracle")
    assert ora.startswith("INSERT /*+ APPEND PARALLEL(root.b, 4) */") and "FETCH FIRST 10 ROWS ONLY" in ora
    ks = batch_statement("a", "b", ["text"], 100, 50, key="id", keyset=True)
    assert "WHERE id > 100 AND id <= 150" in ks
    with pytest.raises(ValueError):
        batch_statement("a; drop", "b", ["text"], 0, 1)


def test_sql_service_writes_inside_data_root(data_root):
    out = SqlBatchService().write_script("sql/load.sql", "a", "b", 10, 4)
    assert out["statements"] == 3
    assert (data_root / "sql" / "load.sql").read_text().count("COMMIT;") == 3
