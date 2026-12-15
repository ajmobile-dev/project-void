"""Local GGUF desk engine. One thread-owned Pyro proxy per turn."""

import json
import re
import threading
import uuid
from contextlib import closing, nullcontext
from dataclasses import dataclass, field
from pathlib import Path

import Pyro5.api

if __package__:
    from . import gemma_engine as shared
    from .chat_sqlite import DB_FILES, ChatDB
else:
    import gemma_engine as shared
    from chat_sqlite import DB_FILES, ChatDB

MODES = shared.MODES
EngineError = shared.EngineError
Waiter = shared.Waiter


def system_text(name, rules_file, where):
    rules = shared.system_text(name, rules_file, where)
    return (
        rules.replace(
            "Gemma 4, through Google AI Studio", "Gemma 4, local GGUF via llama-server"
        )
        or f"You are {name}. {where}"
    )


URI = "PYRO:void-desk@127.0.0.1:3190"


@dataclass
class Session:
    id: str
    cwd: str
    title: str = ""
    updated: str = field(default_factory=shared.now_iso)
    model: str = ""
    mode: str = "default"
    history: list[dict] = field(default_factory=list)


class SqliteStore(shared.SqliteStore):
    def __init__(self, path: Path | str | None = None):
        self.db = ChatDB(
            path or DB_FILES["void"],
            backend="void",
        )

    def new(self, cwd, model=""):
        return Session(str(uuid.uuid4()), cwd, model=model)

    def save(self, s):
        s.updated = shared.now_iso()
        self.db.save_state(
            s.id,
            {"mode": s.mode, "history": s.history},
            cwd=s.cwd,
            model=s.model,
            title=s.title,
        )

    def load(self, sid):
        if not re.fullmatch(r"[0-9a-f-]{36}", sid):
            raise EngineError("bad session id")
        row = self.db.chat(sid)
        if row is None:
            raise EngineError("no such chat")
        state = json.loads(row["state"] or "{}")
        return Session(
            sid,
            row["cwd"],
            row["title"],
            row["updated"],
            row["model"],
            state.get("mode", "default"),
            state.get("history", []),
        )


def _chunk(kind, text, mid):
    return {
        "sessionUpdate": kind + "_chunk",
        "content": {"type": "text", "text": text},
        "messageId": mid,
    }


def replay(s):
    updates = []
    pending = {}
    for i, m in enumerate(s.history):
        role = m["role"]
        if role == "tool":
            card = pending.pop(m["tool_call_id"], None)
            if card:
                output = m["content"]
                status = (
                    "failed"
                    if output.startswith(("Not run:", "Error:"))
                    else "completed"
                )
                updates.append(
                    {
                        **card,
                        "sessionUpdate": "tool_call_update",
                        "status": status,
                        "rawOutput": {"output": output},
                    }
                )
            continue
        if m.get("content"):
            updates.append(
                _chunk(
                    "user_message" if role == "user" else "agent_message",
                    m["content"],
                    f"h{i}",
                )
            )
        for call in m.get("tool_calls", []):
            fn = call["function"]
            tool = shared.TOOLS.get(fn["name"])
            if tool:
                card = shared.acp_view(
                    tool, json.loads(fn["arguments"]), f"h{i}-{call['id']}", "pending"
                )
                pending[call["id"]] = card
                updates.append({"sessionUpdate": "tool_call", **card})
    return updates


def models(engine):
    with engine.connect() as broker:
        model = broker.model_info()["model"]
    return [{"modelId": model, "name": model}]


def _declarations():
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": {
                    "type": "object",
                    "properties": t.params,
                    "required": t.required,
                },
            },
        }
        for t in shared.TOOLS.values()
    ]


class Engine:
    titles = False   # void_acp turns this on; the hub agent keeps the first-message title

    def __init__(self, system_text, broker_uri=URI):
        self.system_text = system_text
        self.broker_uri = broker_uri
        # One model on a CPU: a background title request and the next turn take turns.
        self.lock = threading.Lock()

    def connect(self):
        return Pyro5.api.Proxy(self.broker_uri)

    def run_turn(self, s, text, emit, approve, cancelled=lambda: False):
        try:
            with self.lock, self.connect() as broker:
                return self._turn(broker, s, text, emit, approve, cancelled)
        except (
            Pyro5.errors.PyroError,
            OSError,
            RuntimeError,
            ValueError,
            TypeError,
            KeyError,
        ) as exc:
            raise EngineError(f"Local broker: {exc}") from exc

    def _turn(self, broker, s, text, emit, approve, cancelled):
        info = broker.model_info()
        s.model = info["model"]
        first = ""
        if not s.title:
            plain = re.sub(
                r"^⟦instruction-sets⟧.*?⟦/instruction-sets⟧\s*",
                "",
                text,
                flags=re.DOTALL,
            )
            first = " ".join(plain.split())
            s.title = first[:60] or "Untitled"
            emit({"sessionUpdate": "session_info_update", "title": s.title})
        prefix = (
            [{"role": "system", "content": self.system_text}]
            if self.system_text
            else []
        )
        s.history.append({"role": "user", "content": text})
        usage = dict.fromkeys(
            (
                "inputTokens",
                "outputTokens",
                "totalTokens",
                "cachedReadTokens",
                "thoughtTokens",
            ),
            0,
        )
        answer = ""
        stop = "max_turn_requests"
        for step in range(1, shared.MAX_STEPS + 1):
            if cancelled():
                stop = "cancelled"
                break
            calls = []
            answer = ""
            finish = None
            stream = broker.tool_stream(prefix + s.history, _declarations())
            with closing(stream) if hasattr(stream, "close") else nullcontext(stream):
                for event in stream:
                    if cancelled():
                        break
                    kind = event["type"]
                    if kind in ("text", "thought"):
                        if kind == "text":
                            answer += event["text"]
                        emit(
                            _chunk(
                                "agent_message" if kind == "text" else "agent_thought",
                                event["text"],
                                f"step-{step}-{kind}",
                            )
                        )
                    elif kind == "tool_call":
                        calls.append(event)
                    elif kind == "done":
                        finish = event["finish"]
                        count = event["usage"]
                        usage["inputTokens"] += count["input"]
                        usage["outputTokens"] += count["output"]
                        usage["totalTokens"] = (
                            usage["inputTokens"] + usage["outputTokens"]
                        )
                        emit(
                            {
                                "sessionUpdate": "usage_update",
                                "used": count["input"] + count["output"],
                                "size": info["n_ctx"],
                            }
                        )
                        break
                    if cancelled():
                        break
            message = {"role": "assistant", "content": answer}
            if cancelled():
                if answer:
                    s.history.append(message)
                stop = "cancelled"
                break
            if finish is None:
                raise EngineError("Incomplete stream")
            if not calls or finish == "length":
                s.history.append(message)
                stop = "max_tokens" if finish == "length" else "end_turn"
                break
            message["tool_calls"] = [
                {
                    "type": "function",
                    "id": c["id"],
                    "function": {
                        "name": c["name"],
                        "arguments": json.dumps(c["arguments"], ensure_ascii=False),
                    },
                }
                for c in calls
            ]
            results = []
            for i, c in enumerate(calls):
                # Reuse the very same policy, approval flow, ACP cards and tool error handling.
                fc = shared.types.FunctionCall(
                    id=c["id"], name=c["name"], args=c["arguments"]
                )

                def confirm(card, options):
                    return (
                        not cancelled() and approve(card, options) and not cancelled()
                    )

                part = shared.Engine._call(
                    self, s, fc, f"call_{step}_{i}", emit, confirm, cancelled
                )
                results.append(
                    {
                        "role": "tool",
                        "tool_call_id": c["id"],
                        "content": part.function_response.response["output"],
                    }
                )
            s.history.extend([message, *results])
        if self.titles and first and answer.strip() and stop == "end_turn":
            chat = prefix + list(s.history)
            shared.retitle_later(lambda: self._title(chat), s, emit)
        return {"stopReason": stop, "usage": usage, "text": answer.strip()}

    def _title(self, chat):
        """Ask on the chat's own prefix so llama-server reuses its cache; waits for the turn lock."""
        text = ""
        with self.lock, self.connect() as broker:
            stream = broker.tool_stream(chat + [{"role": "user", "content": shared.TITLE_ASK}],
                                        _declarations(), 768)
            with closing(stream) if hasattr(stream, "close") else nullcontext(stream):
                for event in stream:
                    if event["type"] == "text":
                        text += event["text"]
                    elif event["type"] == "done":
                        break
        return text
