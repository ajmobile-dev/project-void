"""
IInferenceGateway: everything the conversation needs from the model (design §3, quid 7E5A1C00001C), and
GemmaGateway, its implementation over a live Gemma4Server object in the same process.

GemmaGateway is an adapter, not part of Gemma4Server: Gemma4Server is exposed class-wide over Pyro5, so
new public methods there would become remote API. The adapter reuses the server's request building
(_chat_payload: roles, chat template, audio parts, slots), its token budget (prepare_budgeted_payload:
trimming, vision pruning, Context Bank) and its sentence splitter (_sentence_chunks), and does its own
streaming POST so that a turn can be cancelled by closing the HTTP connection (barge-in).
It uses the server by duck typing: no import of gemma4_server or requests.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any, Iterator, Optional, Protocol


class IStreamHandle(Protocol):
    def __iter__(self) -> Iterator[tuple[str, str]]:
        """Yields ("token", delta) for every delta and ("sentence", text) at sentence boundaries."""

    def cancel(self) -> None:
        """Stops generation: closes the connection. Safe from any thread, idempotent."""


class IInferenceGateway(Protocol):
    def budget(self, messages: list[dict], max_new_tokens: int) -> tuple[list[dict], int, dict]:
        """Trims to the context window: (messages, safe_max_new_tokens, telemetry)."""

    def complete(self, messages: list[dict], max_new_tokens: int, slot_key: str, sampling: dict,
                 timeout: float) -> str:
        ...

    def stream(self, messages: list[dict], max_new_tokens: int, slot_key: str, sampling: dict,
               min_sentence_chars: int, timeout: float) -> IStreamHandle:
        ...

    def supports(self, modality: str) -> bool:
        """'vision' / 'audio'."""

    def count_tokens(self, text: str) -> int:
        ...

    def context_tokens(self) -> int:
        """The usable context window (tokens per slot)."""

    def image_tokens(self) -> int:
        """What budget() charges for one image."""

    def add_document(self, filename: str, text: str) -> dict:
        """Context Bank upload: {accepted, file_tokens, message, ...}."""

    def tool_call(self, messages: list[dict], max_new_tokens: int) -> dict:
        """The existing tool router (function_inference): {called, status, function_name, arguments, result, response}."""

    def route_tool(self, messages: list[dict], max_new_tokens: int) -> dict:
        """The same router without the answer pass: {called, status, function_name, arguments, result}. Used inside a
        spoken turn, which streams its own reply. Optional: a gateway without it simply gets no tools in turns."""


class _GemmaStream:
    def __init__(self, gateway: "GemmaGateway", payload: dict, min_sentence_chars: int, timeout: float):
        self._g, self._payload, self._min, self._timeout = gateway, payload, min_sentence_chars, timeout
        self._resp = None
        self.finish_reason = ""        # why the model stopped (stop, length, ...)
        self.reasoning = ""            # "thinking" text: never spoken, kept to explain an empty reply
        self._cancelled = threading.Event()
        self._lock = threading.Lock()

    def cancel(self) -> None:
        self._cancelled.set()
        with self._lock:
            resp = self._resp
        if resp is not None:
            try:
                resp.close()          # unblocks the reading thread; llama-server stops on disconnect
            except Exception:
                pass

    @property
    def cancelled(self) -> bool:
        return self._cancelled.is_set()

    def _deltas(self) -> Iterator[str]:
        client = self._g.server.client
        body = dict(self._payload, stream=True)
        resp = client.session.post(client._url("/v1/chat/completions"), json=body, stream=True,
                                   timeout=(10, self._timeout))
        with self._lock:
            self._resp = resp
        if self._cancelled.is_set():
            resp.close()
            return
        try:
            if resp.status_code >= 400:
                raise RuntimeError(f"[InferenceFailed] llama-server HTTP {resp.status_code}: {resp.text[:500]}")
            for raw in resp.iter_lines():
                if self._cancelled.is_set():
                    return
                if not raw:
                    continue
                line = raw.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    return
                chunk = json.loads(data)
                if isinstance(chunk, dict) and "error" in chunk:
                    raise RuntimeError(f"[InferenceFailed] llama-server stream error: {chunk['error']}")
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    self.finish_reason = str(choice.get("finish_reason") or self.finish_reason)
                    self.reasoning += str(delta.get("reasoning_content") or "")
                    text = delta.get("content")
                    if text:
                        yield text
        except Exception:
            if self._cancelled.is_set():
                return                # the connection was closed on purpose
            raise
        finally:
            resp.close()

    def __iter__(self):
        yield from self._g.server._sentence_chunks(self._deltas(), self._min)


def _served_model(server: Any, max_age: float = 30.0) -> str:
    now = time.monotonic()
    name, asked = getattr(server, "_conversation_model", ("", float("-inf")))
    if now - asked < max_age:
        return name
    try:
        props = server.client.props()
        name = str(props.get("model_path") or props.get("model_alias") or name)
    except Exception:
        name = name or str(getattr(server, "server_model", "") or "")
    name = "" if name == "unknown" else name.replace("\\", "/").rsplit("/", 1)[-1]
    server._conversation_model = (name, now)
    return name


class GemmaGateway:
    def __init__(self, server: Any):
        self.server = server

    def _payload(self, messages, max_new_tokens, slot_key, sampling) -> dict:
        sampling = dict(sampling or {})
        penalties = sampling.pop("penalties", "chat")
        pen = self.server._MEDIA_PENALTIES if penalties == "media" else self.server._CHAT_PENALTIES
        sampling.setdefault("stop", self.server.TARGET_STOPS)
        return self.server._chat_payload(messages, int(max_new_tokens), slot_key=slot_key, **pen, **sampling)

    def budget(self, messages, max_new_tokens):
        return self.server.prepare_budgeted_payload(messages, int(max_new_tokens), apply_vision_pruning=True)

    def complete(self, messages, max_new_tokens, slot_key, sampling, timeout=120.0) -> str:
        client = self.server.client
        body = dict(self._payload(messages, max_new_tokens, slot_key, sampling), stream=False)
        resp = client.session.post(client._url("/v1/chat/completions"), json=body, timeout=(10, timeout))
        if resp.status_code >= 400:
            raise RuntimeError(f"[InferenceFailed] llama-server HTTP {resp.status_code}: {resp.text[:500]}")
        return str(resp.json()["choices"][0]["message"].get("content") or "").strip()

    def open_completion(self, messages, max_new_tokens, slot_key, sampling, timeout=120.0) -> IStreamHandle:
        """complete() as a handle that can be cancelled while it runs (condensing)."""
        return self.stream(messages, max_new_tokens, slot_key, sampling, 18, timeout)

    def stream(self, messages, max_new_tokens, slot_key, sampling, min_sentence_chars=18, timeout=120.0):
        return _GemmaStream(self, self._payload(messages, max_new_tokens, slot_key, sampling),
                            min_sentence_chars, timeout)

    def supports(self, modality: str) -> bool:
        return bool(getattr(self.server, f"supports_{modality}", True))

    def count_tokens(self, text: str) -> int:
        return int(self.server.count_text_tokens(text))

    def context_tokens(self) -> int:
        return int(self.server.get_effective_n_ctx())

    def image_tokens(self) -> int:
        return int(self.server.budget.estimated_tokens_per_image)

    def add_document(self, filename: str, text: str) -> dict:
        return self.server.add_to_context_bank(filename, text)

    def tool_call(self, messages, max_new_tokens) -> dict:
        return self.server.function_inference(messages, max_new_tokens=int(max_new_tokens))

    def route_tool(self, messages, max_new_tokens) -> dict:
        # function_inference is frozen (Andy's tool calling); its own synthesize_response=False skips the answer pass
        return self.server.function_inference(messages, max_new_tokens=int(max_new_tokens), synthesize_response=False)

    def model_name(self, media: bool = False) -> str:
        """The model file llama-server is serving now (asked again every 30 s: it can be swapped under a running
        broker), or '' if unknown. Recorded on everything the model writes."""
        return _served_model(self.server)
