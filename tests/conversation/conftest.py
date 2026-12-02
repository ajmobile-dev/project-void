"""Shared fixtures for the conversation framework tests (offline: a fake gateway records every prompt)."""

import sys
import threading
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "custom_libs"))

from conversation.model import SessionConfig  # noqa: E402


class FakeStream:
    def __init__(self, text: str, delay: float, mode: str):
        self.text, self.delay, self.mode = text, delay, mode
        self.cancelled = threading.Event()

    def cancel(self):
        self.cancelled.set()

    def __iter__(self):
        if self.mode == "hang":
            self.cancelled.wait(30)
            return
        sentence = ""
        for i, word in enumerate(self.text.split(" ")):
            if self.cancelled.is_set():
                return
            if self.mode == "error" and i == 2:
                raise RuntimeError("[InferenceFailed] fake llama-server error")
            if self.delay:
                time.sleep(self.delay)
            tok = word if i == 0 else " " + word
            yield "token", tok
            sentence += tok
            if word.endswith((".", "!", "?")):
                yield "sentence", sentence.strip()
                sentence = ""
        if sentence.strip():
            yield "sentence", sentence.strip()


class FakeGateway:
    """Records every request; replies with canned text. mode: ok | error | hang."""

    def __init__(self, reply="Hello there. How are you today?", delay=0.0, mode="ok", vision_reply="Andy is at the desk.",
                 vision_delay=0.0):
        self.reply, self.delay, self.mode = reply, delay, mode
        self.vision_reply, self.vision_delay = vision_reply, vision_delay
        self.requests = []
        self.streams = []
        self.lock = threading.Lock()
        self.tool_result = {"called": True, "status": "success", "function_name": "utils.get_the_time",
                            "arguments": {}, "result": {"current_time": "noon"}, "response": "It is noon."}

    def _record(self, kind, messages, max_new, slot, sampling):
        with self.lock:
            self.requests.append({"kind": kind, "messages": messages, "max_new": max_new, "slot": slot,
                                  "sampling": dict(sampling or {})})

    def budget(self, messages, max_new_tokens):
        return messages, max_new_tokens, {"n_ctx": 8192, "total_prompt_tokens": 100, "messages_dropped": 0}

    def stream(self, messages, max_new_tokens, slot_key, sampling, min_sentence_chars=18, timeout=120.0):
        self._record("stream", messages, max_new_tokens, slot_key, sampling)
        s = FakeStream(self.reply, self.delay, self.mode)
        self.streams.append(s)
        return s

    def complete(self, messages, max_new_tokens, slot_key, sampling, timeout=120.0):
        self._record("complete", messages, max_new_tokens, slot_key, sampling)
        if self.vision_delay:
            time.sleep(self.vision_delay)
        return self.vision_reply

    def supports(self, modality):
        return True

    n_ctx = 8192

    def count_tokens(self, text):
        return max(1, len(text) // 4)

    def context_tokens(self):
        return self.n_ctx

    def add_document(self, filename, text):
        return {"accepted": True, "file_tokens": len(text) // 4, "message": "ok"}

    def tool_call(self, messages, max_new_tokens):
        self._record("tool", messages, max_new_tokens, "router", {})
        return dict(self.tool_result)

    route_result = None          # None: the router picks no tool; a dict: what route_tool returns; an Exception: raised

    def route_tool(self, messages, max_new_tokens):
        self._record("route", messages, max_new_tokens, "router", {})
        if isinstance(self.route_result, Exception):
            raise self.route_result
        return dict(self.route_result or {"called": False, "status": "no_tool_needed", "function_name": None,
                                          "arguments": {}, "result": None})

    def last(self, kind="stream"):
        with self.lock:
            return [r for r in self.requests if r["kind"] == kind][-1]


def drain(events):
    return list(events)


def text_of(message):
    c = message["content"]
    return c if isinstance(c, str) else "\n".join(p.get("text", "") for p in c if p.get("type") == "text")


@pytest.fixture
def gateway():
    return FakeGateway()


@pytest.fixture
def config():
    return SessionConfig(instructions="You are a test assistant.", assistant_name="Void", user_name="Andy",
                         turn_timeout_s=5, speech_wait_s=2)
