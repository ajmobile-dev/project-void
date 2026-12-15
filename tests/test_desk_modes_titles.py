"""Auto approval mode and model-written chat titles, shared by the AI Studio and Void desks (14 Dec 2026)."""

import threading
import time
from contextlib import nullcontext

import pytest

from custom_libs import gemma_engine as g
from custom_libs import void_engine as v


@pytest.mark.parametrize("command", [
    "ls -la", "git status", "git log --oneline -5 | head -3", "grep -rn foo custom_libs | wc -l",
    "find . -name '*.py'", "cat README.md && pwd", "du -sh /python/docs", "echo hi; date",
    "git -C /python log --oneline -3", "git --no-pager diff --stat",
])
def test_read_only_yes(command):
    assert g.read_only(command)


@pytest.mark.parametrize("command", [
    "rm -rf x", "ls > out.txt", "cat a >> b", "echo $AI_STUDIO_KEY", "echo `id`", "ls $(pwd)",
    "find . -delete", "find . -exec rm {} ;", "sort -o out.txt in.txt", "git push", "git checkout main",
    "git", "sleep 5 &", "cat ~/.ssh/id_rsa", "cat /python/.env", "X=1 ls", "python3 -c 'print(1)'",
    "ls | sh", "sed -i s/a/b/ f", "git -c core.pager=sh log", "git -C /python", "git -C /python push",
    "git diff --ext-diff", "cat 'unclosed", "", "ls\nrm x", "(ls)", "ls < in",
])
def test_read_only_no(command):
    assert not g.read_only(command)


def test_auto_policy(tmp_path):
    cwd = str(tmp_path)
    run, write, fetch = g.TOOLS["run_command"], g.TOOLS["write_file"], g.TOOLS["fetch_url"]
    assert "auto" in [m["id"] for m in g.MODES] and v.MODES is g.MODES
    assert g.policy(run, {"command": "git status"}, "auto", cwd) == "allow"
    assert g.policy(run, {"command": "rm x"}, "auto", cwd) == "ask"
    assert g.policy(write, {"path": "a.txt", "content": ""}, "auto", cwd) == "allow"
    assert g.policy(write, {"path": "/etc/hosts", "content": ""}, "auto", cwd) == "ask"
    assert g.policy(write, {"path": ".env", "content": ""}, "auto", cwd) == "ask"
    assert g.policy(fetch, {"url": "https://example.com"}, "auto", cwd) == "ask"
    # The other modes are unchanged.
    assert g.policy(run, {"command": "git status"}, "default", cwd) == "ask"
    assert g.policy(run, {"command": "git status"}, "accept-edits", cwd) == "ask"
    assert g.policy(run, {"command": "git status"}, "plan", cwd).startswith("deny")


@pytest.mark.parametrize("raw,want", [
    ("Fixing the desk voice\n", "Fixing the desk voice"),
    ('"Model switch test".', "Model switch test"),
    ("Title: **Bat and ball puzzle**", "Bat and ball puzzle"),
    ("\n\n  Config file count  ", "Config file count"),
    ("", ""),
    ("x" * 200, ""),
])
def test_clean_title(raw, want):
    assert g.clean_title(raw) == want


class Fake:
    """A broker that answers the turn, then the title request."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []

    def model_info(self):
        return {"model": "test.gguf", "n_ctx": 8192}

    def tool_stream(self, messages, tools, max_new_tokens=4096):
        self.requests.append((messages, max_new_tokens))
        yield {"type": "thought", "text": "hmm"}
        yield {"type": "text", "text": self.replies.pop(0)}
        yield {"type": "done", "usage": {"input": 5, "output": 2}, "finish": "stop"}


def _engine(fake, titles):
    e = v.Engine("rules")
    e.titles = titles
    e.connect = lambda: nullcontext(fake)
    return e


def _wait_for(pred, seconds=5):
    end = time.time() + seconds
    while time.time() < end and not pred():
        time.sleep(0.02)
    return pred()


def test_void_title(tmp_path):
    fake = Fake("The ball costs 5 cents.", "Bat and ball puzzle")
    s = v.SqliteStore(tmp_path / "void.db").new(str(tmp_path))
    events = []
    _engine(fake, True).run_turn(s, "A bat and a ball cost $1.10 ...", events.append, lambda *_: False)
    assert events[0] == {"sessionUpdate": "session_info_update", "title": "A bat and a ball cost $1.10 ..."}
    assert _wait_for(lambda: s.title == "Bat and ball puzzle")
    assert events[-1] == {"sessionUpdate": "session_info_update", "title": "Bat and ball puzzle"}
    asked, limit = fake.requests[1]
    assert asked[0] == {"role": "system", "content": "rules"} and asked[-1]["content"] == g.TITLE_ASK
    assert asked[:-1] == [{"role": "system", "content": "rules"}, *s.history]   # same prefix: cache reuse
    assert limit == 768 and len(s.history) == 2                                   # the ask is not kept


def test_void_title_off_and_second_turn(tmp_path):
    fake = Fake("one", "two")
    s = v.SqliteStore(tmp_path / "void.db").new(str(tmp_path))
    e = _engine(fake, False)                       # hub agents: no extra call
    e.run_turn(s, "first", lambda u: None, lambda *_: False)
    time.sleep(0.2)
    assert len(fake.requests) == 1 and s.title == "first"
    e.titles = True
    e.run_turn(s, "second", lambda u: None, lambda *_: False)   # the chat already has a title
    time.sleep(0.2)
    assert len(fake.requests) == 2 and s.title == "first"


def test_void_title_waits_for_lock(tmp_path):
    fake = Fake("answer", "Locked title")
    s = v.SqliteStore(tmp_path / "void.db").new(str(tmp_path))
    e = _engine(fake, True)
    e.lock.acquire()                    # a turn is running
    threading.Thread(target=lambda: e.run_turn(s, "hi", lambda u: None, lambda *_: False)).start()
    time.sleep(0.3)
    assert fake.requests == []          # the turn itself waits for the lock too
    e.lock.release()
    assert _wait_for(lambda: s.title == "Locked title")


def test_ai_studio_title_opt_in(monkeypatch):
    monkeypatch.setenv("AI_STUDIO_KEY", "test-not-a-key")
    e = g.Engine("rules")
    assert e.titles is False
    seen = []
    monkeypatch.setattr(e, "_title", lambda model, first, reply: seen.append((model, first, reply)) or "Short title")
    s = g.Session(id="x", cwd="/tmp", model="gemma-4-31b-it")
    events = []
    g.retitle_later(lambda: e._title(s.model, "question", "answer"), s, events.append)
    assert _wait_for(lambda: s.title == "Short title")
    assert seen == [("gemma-4-31b-it", "question", "answer")] and events[-1]["title"] == "Short title"
