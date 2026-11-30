"""
HTTP embedders for the memory bank. The models run elsewhere (the broker stays free of model dependencies):

  TextEmbedder    llama-server --embeddings with EmbeddingGemma-300m: POST /v1/embeddings
  VisionEmbedder  a picture/text encoder (SigLIP 2 base): POST /embed {"images": [base64]} or {"texts": [...]}
                  -> {"model": name, "vectors": [[...], ...]}

A slow or dead embedder must not delay a reply: queries have a short deadline, and after a failure they are
skipped for a while (recall then works by words).
"""

from __future__ import annotations

import base64
import json
import time
import urllib.request

# EmbeddingGemma's own prompts: a question and a passage are embedded differently.
QUERY, PASSAGE = "task: search result | query: ", "title: none | text: "
MAX_CHARS = 6000        # its window is 2,048 tokens


def _post(url: str, body: dict, timeout: float) -> dict:
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


class TextEmbedder:
    def __init__(self, base_url: str, model: str = "embeddinggemma-300m", timeout: float = 60.0,
                 query_timeout: float = 1.5, retry_after: float = 30.0):
        self.url = base_url.rstrip("/").removesuffix("/v1") + "/v1/embeddings"
        self.model = "embeddinggemma-300m" if model == "embedding" else model
        self.timeout, self.query_timeout, self.retry_after = timeout, query_timeout, retry_after
        self._down_until = 0.0

    def _embed(self, texts: list[str], timeout: float) -> list[list[float]]:
        data = _post(self.url, {"input": texts, "model": self.model}, timeout)["data"]
        vectors = [d["embedding"] for d in sorted(data, key=lambda d: d.get("index", 0))]
        if len(vectors) != len(texts):
            raise RuntimeError(f"asked for {len(texts)} vectors, got {len(vectors)}")
        return vectors

    def embed(self, texts: list[str]) -> list[list[float]]:
        return self._embed([PASSAGE + t[:MAX_CHARS] for t in texts], self.timeout)

    def embed_query(self, text: str) -> list[float]:
        if time.monotonic() < self._down_until:
            raise RuntimeError("the text embedder failed recently; not asking again yet")
        try:
            return self._embed([QUERY + text[:MAX_CHARS]], self.query_timeout)[0]
        except Exception:
            self._down_until = time.monotonic() + self.retry_after
            raise


class VisionEmbedder:
    def __init__(self, base_url: str, model: str = "siglip2-base-patch16-224", timeout: float = 60.0):
        self.url, self.model, self.timeout = base_url.rstrip("/") + "/embed", model, timeout

    def _embed(self, body: dict, n: int) -> list[list[float]]:
        reply = _post(self.url, body, self.timeout)
        if reply.get("model") != self.model or len(reply["vectors"]) != n:
            raise RuntimeError(f"expected {n} vectors from {self.model}, got {len(reply['vectors'])} from {reply.get('model')}")
        return reply["vectors"]

    def embed_images(self, images: list[bytes]) -> list[list[float]]:
        return self._embed({"images": [base64.b64encode(i).decode() for i in images]}, len(images))

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return self._embed({"texts": texts}, len(texts))
