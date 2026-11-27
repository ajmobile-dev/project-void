"""DocumentService: turn dropped documents into text and add them to the RAG index.

Pegasus service 12 (Documents and memory). The Delores UI's document drop
pane (bin/dash_modules/docs_drop_pane.py, kept in place) extracts PDF text
with PyMuPDF for the current chat. This service does the same server-side
for any client and can store the text in RagService for later questions.

Author: Beck (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

from pegasus.common import BeckService, expose, service_method, unwrap_pyro_bytes

TEXT_TYPES = ("txt", "md", "csv", "json", "xml", "html", "py", "sh", "log")


def extract_text(data: bytes, kind: str) -> dict:
    kind = kind.lower().lstrip(".")
    if kind == "pdf":
        import fitz  # PyMuPDF

        with fitz.open(stream=data, filetype="pdf") as doc:
            pages = [page.get_text() for page in doc]
        return {"kind": "pdf", "pages": len(pages), "text": "\n\n".join(p.strip() for p in pages if p.strip())}
    if kind in ("docx",):
        import io

        import docx  # python-docx

        d = docx.Document(io.BytesIO(data))
        return {"kind": "docx", "pages": None, "text": "\n".join(p.text for p in d.paragraphs if p.text.strip())}
    if kind in TEXT_TYPES:
        return {"kind": kind, "pages": None, "text": data.decode("utf-8", errors="replace")}
    raise ValueError(f"[unsupported_type] {kind!r}; supported: pdf, docx, {', '.join(TEXT_TYPES)}")


@expose
class DocumentService(BeckService):
    object_id = "pegasus.documents"

    def __init__(self, rag=None) -> None:
        super().__init__()
        self._rag = rag

    def _rag_service(self):
        if self._rag is None:
            from .rag_service import RagService

            self._rag = RagService()
        return self._rag

    @service_method
    def extract(self, data, kind: str, max_chars: int = 200_000) -> dict:
        """Text from a document's bytes (pdf, docx or plain-text types)."""
        out = extract_text(unwrap_pyro_bytes(data), kind)
        out["chars"] = len(out["text"])
        out["truncated"] = out["chars"] > max_chars
        out["text"] = out["text"][:max_chars]
        return out

    @service_method
    def ingest(self, data, kind: str, title: str, chunk_size: int = 500, chunk_overlap: int = 50) -> dict:
        """Extract and add a document to the RAG index (memory or pgvector, per RagService)."""
        text = extract_text(unwrap_pyro_bytes(data), kind)["text"]
        if not text.strip():
            raise ValueError("[empty_document] no text found (scanned PDF?)")
        added = self._rag_service().add_texts([text], [{"title": title, "kind": kind}], chunk_size=chunk_size,
                                              chunk_overlap=chunk_overlap)
        return {"title": title, "chars": len(text), **added}
