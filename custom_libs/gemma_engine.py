"""
gemma_engine — a tool-using agent loop on Gemma through Google AI Studio (AI_STUDIO_KEY).

It does for Gemma what agy does for Gemini: keeps chats on disk, streams thoughts and text, calls tools and asks
before anything with side effects. Two front ends use it:

  bin/gemma_acp    speaks the Agent Client Protocol on stdio, so bin/gideon_desk can drive it like `agy acp`
  bin/gemma_agent  answers on the MX chat hub, where nothing with side effects is ever approved

There is no sandbox: approval is the only gate. Reads run without asking unless the path looks like a secret.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from google import genai
from google.genai import errors as genai_errors
from google.genai import types

# Chat models on the AI Studio free tier (aistudio.google.com/docs/pricing, read 2026-12-13). The API does not say which
# tier a model is on, so this list is kept by hand; free_models() trims it to what the key can actually see.
FREE_MODELS = [
    {"modelId": "gemma-4-31b-it", "name": "Gemma 4 31B"},
    {"modelId": "gemma-4-26b-a4b-it", "name": "Gemma 4 26B A4B"},
    {"modelId": "gemini-4-hydrogen", "name": "Gemini 4 Hydrogen"},
    {"modelId": "gemini-3.8-flash", "name": "Gemini 3.8 Flash"},
    {"modelId": "gemini-3.6-flash", "name": "Gemini 3.6 Flash"},
    {"modelId": "gemini-3.5-flash-lite", "name": "Gemini 3.5 Flash-Lite"},
    {"modelId": "gemini-3.1-flash-lite", "name": "Gemini 3.1 Flash-Lite"},
]
MODELS = FREE_MODELS
DEFAULT_MODEL = "gemma-4-31b-it"


def thinking_levels(model: str) -> list[tuple[str, str]]:
    """The thinking levels AI Studio takes for this model (tested 12-16: Gemma 4 takes only minimal and high,
    Gemini 4 takes low, medium and high, not minimal). '' (the model's own default) is high for both."""
    if model.startswith("gemma"):
        return [("minimal", "Off"), ("high", "High")]
    return [("low", "Low"), ("medium", "Medium"), ("high", "High")]


def free_models(client) -> list[dict[str, str]]:
    """The free-tier chat models this key can see, in FREE_MODELS order (all of them if the listing fails)."""
    try:
        seen = {m.name.removeprefix("models/") for m in client.models.list()}
    except Exception:
        return list(FREE_MODELS)
    return [m for m in FREE_MODELS if m["modelId"] in seen]
MODES = [
    {"id": "default", "name": "Ask first", "description": "Ask before commands, file writes and web fetches."},
    {"id": "accept-edits", "name": "Accept edits", "description": "Write files in the workspace without asking; still ask before commands."},
    {"id": "auto", "name": "Auto", "description": "Write files in the workspace and run read-only commands without asking; ask before anything else."},
    {"id": "plan", "name": "Plan", "description": "Read only: no commands, writes or fetches."},
]
CONTEXT_TOKENS = 256_000
MAX_STEPS = 40
OUTPUT_LIMIT = 30_000
SENSITIVE = re.compile(
    r"(\.key|\.pem|\.p12|\.pfx|id_rsa|id_ed25519|\.env|\.netrc|\.pgpass)$|/\.ssh/|/\.gnupg/|aws-keys|^/aws/|"
    r"\.config/mx-chat|oauth|token|credential|secret|password|antigravity",
    re.IGNORECASE,
)

Emit = Callable[[dict[str, Any]], None]
Approve = Callable[[dict[str, Any], list[dict[str, str]]], bool]


class EngineError(RuntimeError):
    pass


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- tools

def _resolve(path: str, cwd: str) -> Path:
    p = Path(os.path.expanduser(path or "."))
    return (p if p.is_absolute() else Path(cwd) / p).resolve()


def _cut(text: str) -> str:
    return text if len(text) <= OUTPUT_LIMIT else text[:OUTPUT_LIMIT] + f"\n… ({len(text) - OUTPUT_LIMIT} more characters cut)"


def _run_command(args: dict[str, Any], cwd: str) -> str:
    timeout = min(int(args.get("timeout_seconds") or 120), 900)
    try:
        proc = subprocess.run(["bash", "-lc", str(args["command"])], cwd=cwd, capture_output=True, text=True,
                              timeout=timeout, errors="replace", stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or "") + (exc.stderr or "") if isinstance(exc.stdout, str) else ""
        return _cut(f"Command timed out after {timeout} s.\n\n{out}")
    return _cut(f"Command exited with code {proc.returncode}.\n\n{proc.stdout}{proc.stderr}")


def _read_file(args: dict[str, Any], cwd: str) -> str:
    p = _resolve(args["path"], cwd)
    lines = p.read_text(errors="replace").splitlines()
    start = max(int(args.get("start_line") or 1), 1)
    end = int(args.get("end_line") or len(lines))
    body = "\n".join(f"{n}: {line}" for n, line in enumerate(lines[start - 1:end], start))
    return _cut(f"{p} ({len(lines)} lines)\n{body}")


def _write_file(args: dict[str, Any], cwd: str) -> str:
    p = _resolve(args["path"], cwd)
    p.parent.mkdir(parents=True, exist_ok=True)
    existed = p.exists()
    p.write_text(str(args.get("content", "")))
    return f"{'Overwrote' if existed else 'Created'} {p} ({len(str(args.get('content', '')))} characters)."


def _list_dir(args: dict[str, Any], cwd: str) -> str:
    p = _resolve(args.get("path") or ".", cwd)
    rows = []
    for child in sorted(p.iterdir(), key=lambda c: (not c.is_dir(), c.name))[:500]:
        rows.append(child.name + ("/" if child.is_dir() else ""))
    return _cut(f"{p}\n" + "\n".join(rows))


def _search(args: dict[str, Any], cwd: str) -> str:
    p = _resolve(args.get("path") or ".", cwd)
    cmd = ["grep", "-rIn", "--max-count=20", "-E", str(args["pattern"]), str(p),
           "--exclude-dir=.git", "--exclude-dir=node_modules", "--exclude-dir=.venv", "--exclude-dir=__pycache__"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, errors="replace")
    except subprocess.TimeoutExpired:
        return "Search timed out after 60 s; narrow the path."
    lines = proc.stdout.splitlines()
    return _cut("\n".join(lines[:300]) + (f"\n… {len(lines) - 300} more matches" if len(lines) > 300 else "")) or "No matches."


def _fetch_url(args: dict[str, Any], cwd: str) -> str:
    import httpx
    r = httpx.get(str(args["url"]), timeout=30, follow_redirects=True, headers={"User-Agent": "gemma-desk/1"})
    text = r.text
    if "html" in r.headers.get("content-type", ""):
        text = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", text)
        text = re.sub(r"(?s)<[^>]+>", " ", text)
        text = re.sub(r"[ \t\r\f\v]+", " ", re.sub(r"\n\s*\n+", "\n\n", text))
    return _cut(f"HTTP {r.status_code} {r.url}\n\n{text.strip()}")


@dataclass
class Tool:
    name: str
    kind: str
    description: str
    params: dict[str, Any]
    required: list[str]
    run: Callable[[dict[str, Any], str], str]

    def declaration(self) -> types.FunctionDeclaration:
        return types.FunctionDeclaration(name=self.name, description=self.description,
                                         parameters={"type": "object", "properties": self.params,
                                                     "required": self.required})


TOOLS = {t.name: t for t in [
    Tool("run_command", "execute", "Run a bash command in the working directory and return its output.",
         {"command": {"type": "string"}, "timeout_seconds": {"type": "integer", "description": "default 120"}},
         ["command"], _run_command),
    Tool("read_file", "read", "Read a text file, optionally a line range. Lines come back numbered.",
         {"path": {"type": "string"}, "start_line": {"type": "integer"}, "end_line": {"type": "integer"}},
         ["path"], _read_file),
    Tool("write_file", "edit", "Create or overwrite a text file with the given content.",
         {"path": {"type": "string"}, "content": {"type": "string"}}, ["path", "content"], _write_file),
    Tool("list_dir", "read", "List a directory.", {"path": {"type": "string"}}, [], _list_dir),
    Tool("search", "search", "Search files under a path for an extended regular expression (grep -rIn).",
         {"pattern": {"type": "string"}, "path": {"type": "string"}}, ["pattern"], _search),
    Tool("fetch_url", "fetch", "Fetch a web page or URL over HTTP GET and return its text.",
         {"url": {"type": "string"}}, ["url"], _fetch_url),
]}


# Auto mode runs these without asking. Each must only read; the arguments are checked in read_only().
READ_ONLY = {"ls", "cat", "head", "tail", "wc", "grep", "egrep", "fgrep", "rg", "find", "pwd", "echo", "date",
             "which", "whoami", "id", "uname", "hostname", "df", "du", "ps", "file", "stat", "tree", "sort", "uniq",
             "cut", "diff", "cmp", "basename", "dirname", "realpath", "readlink", "jq", "nproc", "free", "uptime",
             "lscpu", "true", "md5sum", "sha256sum", "column"}
READ_ONLY_GIT = {"status", "log", "diff", "show", "ls-files", "blame", "rev-parse", "describe", "shortlog"}
JOINERS = {"|", "&&", "||", ";"}


def read_only(command: str) -> bool:
    """True only for plain pipelines of known read-only commands: no redirection, substitution, variables,
    background jobs, writing flags or secret-looking paths. Anything unclear counts as not read-only."""
    if not command.strip() or any(c in command for c in "`$\n\\"):
        return False
    try:
        lex = shlex.shlex(command, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        words = list(lex)
    except ValueError:
        return False
    segments: list[list[str]] = [[]]
    for w in words:
        if w in JOINERS:
            segments.append([])
        elif set(w) <= set("();<>|&"):   # redirection, subshells, background jobs
            return False
        else:
            segments[-1].append(w)
    for seg in segments:
        if not seg or seg[0] not in READ_ONLY | {"git"} or "=" in seg[0]:
            return False
        name, rest = seg[0], seg[1:]
        if any(SENSITIVE.search(w) for w in rest):
            return False
        if name == "git":
            while rest[:1] == ["--no-pager"] or (rest[:1] == ["-C"] and len(rest) > 1):   # -c stays out: it can set a pager
                rest = rest[1:] if rest[0] == "--no-pager" else rest[2:]
            if not rest or rest[0] not in READ_ONLY_GIT or "--output" in " ".join(rest) or "--ext-diff" in rest:
                return False
        if name == "find" and any(w in ("-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0",
                                        "-fprintf", "-fls") for w in rest):
            return False
        if name == "sort" and any(w == "-o" or w.startswith(("-o", "--output")) for w in rest):
            return False
    return True


def policy(tool: Tool, args: dict[str, Any], mode: str, cwd: str) -> str:
    """'allow', 'ask' or 'deny: reason'."""
    path = str(_resolve(args["path"], cwd)) if args.get("path") else ""
    if tool.kind in ("read", "search"):
        return "ask" if path and SENSITIVE.search(path) else "allow"
    if mode == "plan":
        return "deny: plan mode is read only"
    if tool.kind == "edit" and mode in ("accept-edits", "auto") and path.startswith(cwd.rstrip("/") + "/") \
            and not SENSITIVE.search(path):
        return "allow"
    if tool.kind == "execute" and mode == "auto" and read_only(str(args.get("command", ""))):
        return "allow"
    return "ask"


TITLE_ASK = ("Give this chat a title of two to six words that says what it is about. "
             "Reply with the title only: no quotes, no full stop, no tools.")


def clean_title(text: str) -> str:
    """The model's title, tidied; empty when it gave nothing usable."""
    line = next((ln for ln in (text or "").splitlines() if ln.strip()), "")
    line = re.sub(r"^\s*(title\s*:\s*)?", "", line, flags=re.IGNORECASE).strip(" \t#*_`\"'“”‘’.")
    return line[:60].strip() if 0 < len(line) <= 90 else ""


def retitle_later(make: Callable[[], str], s: Any, emit: Emit) -> None:
    """Ask for a better title in the background; the first-message title stays if it fails."""
    def run() -> None:
        try:
            title = clean_title(make())
        except Exception:   # noqa: BLE001 - a title is never worth an error message
            return
        if title:
            s.title = title
            emit({"sessionUpdate": "session_info_update", "title": title})
    threading.Thread(target=run, daemon=True, name="retitle").start()


def acp_view(tool: Tool, args: dict[str, Any], call_id: str, status: str) -> dict[str, Any]:
    """The tool call as an ACP update. `args` also gets agy's key names so the desk shows it the same way."""
    shown = dict(args)
    if tool.name == "run_command":
        shown["CommandLine"] = args.get("command", "")
        title = args.get("command", "")
    elif tool.name == "write_file":
        shown.update(Path=args.get("path", ""), Content=args.get("content", ""))
        title = f"File {args.get('path', '')}"
    elif tool.name == "fetch_url":
        shown["Url"] = args.get("url", "")
        title = args.get("url", "")
    elif tool.name == "search":
        title = f"{args.get('pattern', '')} in {args.get('path') or '.'}"
    else:
        shown["Path"] = args.get("path", ".")
        title = args.get("path") or "."
    return {"toolCallId": call_id, "name": tool.name, "kind": tool.kind, "title": title, "status": status,
            "args": shown, "rawInput": args}


# ---------------------------------------------------------------- sessions

@dataclass
class Session:
    id: str
    cwd: str
    title: str = ""
    updated: str = field(default_factory=now_iso)
    model: str = DEFAULT_MODEL
    mode: str = "default"
    history: list[types.Content] = field(default_factory=list)
    thinking: str = ""            # a thinking_levels() value; '' leaves the model's default (high)


class Store:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)

    def new(self, cwd: str, model: str = DEFAULT_MODEL) -> Session:
        return Session(id=str(uuid.uuid4()), cwd=cwd, model=model)

    def save(self, s: Session) -> None:
        s.updated = now_iso()
        data = {"id": s.id, "cwd": s.cwd, "title": s.title, "updated": s.updated, "model": s.model, "mode": s.mode,
                "thinking": s.thinking,
                "history": [c.model_dump(mode="json", exclude_none=True) for c in s.history]}
        tmp = self.root / f".{s.id}.tmp"
        tmp.write_text(json.dumps(data, ensure_ascii=False))
        tmp.replace(self.root / f"{s.id}.json")

    def load(self, sid: str) -> Session:
        if not re.fullmatch(r"[0-9a-f-]{36}", sid):
            raise EngineError("bad session id")
        data = json.loads((self.root / f"{sid}.json").read_text())
        return Session(id=data["id"], cwd=data["cwd"], title=data.get("title", ""), updated=data.get("updated", ""),
                       model=data.get("model", DEFAULT_MODEL), mode=data.get("mode", "default"),
                       thinking=data.get("thinking", ""),
                       history=[types.Content.model_validate(c) for c in data.get("history", [])])

    def delete(self, sid: str) -> None:
        if not re.fullmatch(r"[0-9a-f-]{36}", sid):
            raise EngineError("bad session id")
        (self.root / f"{sid}.json").unlink(missing_ok=True)

    def list(self) -> list[dict[str, str]]:
        out = []
        for f in self.root.glob("*.json"):
            try:
                data = json.loads(f.read_text())
            except (OSError, ValueError):
                continue
            out.append({"sessionId": data["id"], "cwd": data["cwd"], "title": data.get("title") or "Untitled",
                        "updatedAt": data.get("updated", "")})
        return sorted(out, key=lambda s: s["updatedAt"], reverse=True)


def replay(s: Session) -> list[dict[str, Any]]:
    """Turn a saved history back into the ACP updates the desk would have seen live."""
    updates: list[dict[str, Any]] = []
    pending: list[tuple[str, Tool, dict[str, Any]]] = []
    step = 0
    for content in s.history:
        for part in content.parts or []:
            if content.role == "user" and part.function_response is not None and pending:
                call_id, tool, args = pending.pop(0)
                view = acp_view(tool, args, call_id, "completed")
                view["rawOutput"] = {"output": str((part.function_response.response or {}).get("output", ""))}
                updates.append({"sessionUpdate": "tool_call_update", **view})
            elif content.role == "user" and part.text:
                updates.append({"sessionUpdate": "user_message_chunk", "content": {"type": "text", "text": part.text}})
            elif content.role == "model" and part.function_call is not None:
                tool = TOOLS.get(part.function_call.name or "")
                if tool:
                    step += 1
                    call_id = f"r{step}"
                    args = dict(part.function_call.args or {})
                    pending.append((call_id, tool, args))
                    updates.append({"sessionUpdate": "tool_call", **acp_view(tool, args, call_id, "pending")})
            elif content.role == "model" and part.text:
                kind = "agent_thought_chunk" if part.thought else "agent_message_chunk"
                updates.append({"sessionUpdate": kind, "content": {"type": "text", "text": part.text},
                                "messageId": f"h{id(content)}"})
    return updates


# ---------------------------------------------------------------- the loop

class Engine:
    titles = False   # the desk turns this on; hub agents keep the first-message title and save the extra call

    def __init__(self, system_text: str, api_key: str | None = None) -> None:
        key = api_key or os.environ.get("AI_STUDIO_KEY") or os.environ.get("GEMINI_API_KEY")
        if not key:
            raise EngineError("AI_STUDIO_KEY is not set")
        self.client = genai.Client(api_key=key)
        self.system_text = system_text
        self.declarations = types.Tool(function_declarations=[t.declaration() for t in TOOLS.values()])

    def _config(self, s: Session) -> types.GenerateContentConfig:
        note = (f"\n\nWorking directory: {s.cwd}. Today is {datetime.now().strftime('%A %d %B %Y')}. "
                f"Approval mode: {s.mode}.")
        return types.GenerateContentConfig(system_instruction=self.system_text + note, tools=[self.declarations],
                                           thinking_config=types.ThinkingConfig(
                                               include_thoughts=True, thinking_level=s.thinking.upper() or None))

    def _stream(self, s: Session):
        for attempt in range(4):
            try:
                return self.client.models.generate_content_stream(model=s.model, contents=s.history,
                                                                  config=self._config(s))
            except genai_errors.APIError as exc:
                if getattr(exc, "code", 0) in (429, 500, 503) and attempt < 3:
                    time.sleep(4 * (attempt + 1))
                    continue
                raise EngineError(f"AI Studio error {getattr(exc, 'code', '')}: {exc}") from exc
        raise EngineError("AI Studio did not answer")

    def run_turn(self, s: Session, text: str, emit: Emit, approve: Approve,
                 cancelled: Callable[[], bool] = lambda: False) -> dict[str, Any]:
        """One user turn: stream, run tools, repeat until the model answers without calling a tool."""
        if not s.model:
            raise EngineError("Select a model first")
        first = ""
        if not s.title:   # the desk app's instruction-set block is not the chat's subject
            plain = re.sub(r"^⟦instruction-sets⟧.*?⟦/instruction-sets⟧\s*", "", text, flags=re.S)
            first = " ".join(plain.split())
            s.title = first[:60] or "Untitled"
            emit({"sessionUpdate": "session_info_update", "title": s.title})
        s.history.append(types.Content(role="user", parts=[types.Part(text=text)]))
        usage = {"inputTokens": 0, "outputTokens": 0, "cachedReadTokens": 0, "thoughtTokens": 0, "totalTokens": 0}
        answer: list[str] = []
        stop = "end_turn"
        for step in range(1, MAX_STEPS + 1):
            parts: list[types.Part] = []
            meta = None
            try:
                for chunk in self._stream(s):
                    if chunk.usage_metadata:
                        meta = chunk.usage_metadata
                    cand = chunk.candidates[0] if chunk.candidates else None
                    for part in (cand.content.parts or []) if cand and cand.content else []:
                        _merge(parts, part)
                        if part.text:
                            kind = "agent_thought_chunk" if part.thought else "agent_message_chunk"
                            emit({"sessionUpdate": kind, "content": {"type": "text", "text": part.text},
                                  "messageId": f"step-{step}{'-t' if part.thought else ''}"})
                    if cancelled():
                        stop = "cancelled"
                        break
            except genai_errors.APIError as exc:
                raise EngineError(f"AI Studio error {getattr(exc, 'code', '')}: {exc}") from exc
            if meta:
                usage["inputTokens"] += meta.prompt_token_count or 0
                usage["outputTokens"] += (meta.candidates_token_count or 0) + (meta.thoughts_token_count or 0)
                usage["thoughtTokens"] += meta.thoughts_token_count or 0
                usage["cachedReadTokens"] += meta.cached_content_token_count or 0
                usage["totalTokens"] = usage["inputTokens"] + usage["outputTokens"]
                emit({"sessionUpdate": "usage_update", "used": meta.total_token_count or 0, "size": CONTEXT_TOKENS})
            calls = [p for p in parts if p.function_call is not None]
            if stop == "cancelled":
                kept = [p for p in parts if p.text and not p.thought]
                if kept:
                    s.history.append(types.Content(role="model", parts=kept))
                break
            s.history.append(types.Content(role="model", parts=parts or [types.Part(text="")]))
            answer = [p.text for p in parts if p.text and not p.thought]
            if not calls:
                break
            responses = []
            for i, part in enumerate(calls):
                responses.append(self._call(s, part.function_call, f"call_{step}_{i}", emit, approve, cancelled))
            s.history.append(types.Content(role="user", parts=responses))
            if cancelled():
                stop = "cancelled"
                break
        else:
            stop = "max_turn_requests"
        reply = "".join(answer).strip()
        if self.titles and first and reply and stop == "end_turn":
            retitle_later(lambda: self._title(s.model, first, reply), s, emit)
        return {"stopReason": stop, "usage": usage, "text": reply}

    def _title(self, model: str, first: str, reply: str) -> str:
        chat = f"User: {first[:2000]}\n\nAssistant: {reply[:2000]}"
        r = self.client.models.generate_content(model=model, contents=f"{TITLE_ASK}\n\n{chat}")
        parts = (r.candidates[0].content.parts or []) if r.candidates and r.candidates[0].content else []
        return "".join(p.text for p in parts if p.text and not p.thought)

    def _call(self, s: Session, fc: types.FunctionCall, call_id: str, emit: Emit, approve: Approve,
              cancelled: Callable[[], bool]) -> types.Part:
        name = fc.name or ""
        args = dict(fc.args or {})
        tool = TOOLS.get(name)

        def reply(output: str) -> types.Part:
            return types.Part(function_response=types.FunctionResponse(id=fc.id, name=name,
                                                                       response={"output": output}))

        if tool is None:
            return reply(f"There is no tool named {name}.")
        emit({"sessionUpdate": "tool_call", **acp_view(tool, args, call_id, "pending")})
        decision = "deny: cancelled" if cancelled() else policy(tool, args, s.mode, s.cwd)
        if decision == "ask":
            options = [{"optionId": "allow", "name": "Allow", "kind": "allow_once"},
                       {"optionId": "deny", "name": "Deny", "kind": "reject_once"}]
            decision = "allow" if approve(acp_view(tool, args, call_id, "pending"), options) else "deny: Andy said no"
        if decision != "allow":
            reason = decision.split(":", 1)[1].strip() if ":" in decision else decision
            update = acp_view(tool, args, call_id, "failed")
            update["rawOutput"] = {"output": f"Not run: {reason}."}
            emit({"sessionUpdate": "tool_call_update", **update})
            return reply(f"Not run: {reason}. Do not retry it the same way; say what you need instead.")
        emit({"sessionUpdate": "tool_call_update", **acp_view(tool, args, call_id, "in_progress")})
        try:
            output, status = tool.run(args, s.cwd), "completed"
        except Exception as exc:  # the model hears about tool errors; they never end the turn
            output, status = f"Error: {type(exc).__name__}: {exc}", "failed"
        update = acp_view(tool, args, call_id, status)
        update["rawOutput"] = {"output": output}
        emit({"sessionUpdate": "tool_call_update", **update})
        return reply(output)


def _merge(parts: list[types.Part], part: types.Part) -> None:
    """Join streamed text pieces of the same kind; keep calls and signed parts as they came."""
    last = parts[-1] if parts else None
    if (last is not None and part.text is not None and last.text is not None and part.function_call is None
            and not part.thought_signature and not last.thought_signature and bool(part.thought) == bool(last.thought)):
        last.text += part.text
    elif part.text or part.function_call is not None or part.thought_signature:
        parts.append(part.model_copy())


def system_text(name: str, rules_file: Path, where: str) -> str:
    rules = rules_file.read_text() if rules_file.is_file() else ""
    return rules.replace("{name}", name).replace("{where}", where)


class Waiter:
    """Blocks a turn until the front end answers a permission request."""

    def __init__(self) -> None:
        self.event = threading.Event()
        self.allowed = False

    def set(self, allowed: bool) -> None:
        self.allowed = allowed
        self.event.set()


class SqliteStore(Store):
    """Store over /python/databases/sqlite/ai_studio.db: the model history (the engine's memory) lives in
    chats.state; the desk writes the readable entries, titles and flags into the same file."""

    def __init__(self, path: Path | str | None = None) -> None:
        from chat_sqlite import DB_FILES, ChatDB
        self.db = ChatDB(path or DB_FILES["gemma"], backend="gemma")

    def save(self, s: Session) -> None:
        s.updated = now_iso()
        state = {"mode": s.mode, "thinking": s.thinking,
                 "history": [c.model_dump(mode="json", exclude_none=True) for c in s.history]}
        self.db.save_state(s.id, state, cwd=s.cwd, model=s.model, title=s.title)

    def load(self, sid: str) -> Session:
        if not re.fullmatch(r"[0-9a-f-]{36}", sid):
            raise EngineError("bad session id")
        row = self.db.chat(sid)
        if row is None:
            raise EngineError("no such chat")
        state = json.loads(row["state"]) if row["state"] else {}
        return Session(id=row["id"], cwd=row["cwd"], title=row["title"], updated=row["updated"],
                       model=row["model"], mode=state.get("mode", "default"), thinking=state.get("thinking", ""),
                       history=[types.Content.model_validate(c) for c in state.get("history", [])])

    def delete(self, sid: str) -> None:
        if not re.fullmatch(r"[0-9a-f-]{36}", sid):
            raise EngineError("bad session id")
        self.db.delete_chat(sid)

    def list(self) -> list[dict[str, str]]:
        return [{"sessionId": r["id"], "cwd": self.db.chat(r["id"])["cwd"], "title": r["title"] or "Untitled",
                 "updatedAt": r["updated"]} for r in self.db.list_chats()]
