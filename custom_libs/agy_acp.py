"""
agy_acp — small client for `agy acp` (Agent Client Protocol over stdio).

ACP is JSON-RPC 2.0, one JSON object per line. Unlike agy's stream-json mode,
it asks the client before a tool runs (`session/request_permission`), which is
what lets a front end show approval cards.

    client = AcpClient(cwd="/python", on_message=print)
    client.start()
    client.request("session/new", {"cwd": "/python", "mcpServers": []}, done)

Callbacks run on the reader thread. `on_message(msg)` gets every notification
and every request from agy; answer requests with `respond(id, result)`.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
from typing import Any, Callable

Callback = Callable[[dict[str, Any]], None]


class AcpError(RuntimeError):
    pass


class AcpClient:
    def __init__(
        self,
        *,
        cwd: str,
        on_message: Callback,
        on_exit: Callable[[int | None, str], None] | None = None,
        agy_bin: str | None = None,
        extra_args: list[str] | None = None,
        command: list[str] | None = None,
    ) -> None:
        self.cwd = cwd
        self.on_message = on_message
        self.on_exit = on_exit
        self.agy_bin = agy_bin or shutil.which("agy") or "/python/.local/bin/agy"
        self.extra_args = list(extra_args or [])
        # Any other ACP server (bin/gemma_acp) can stand in for `agy acp`.
        self.command = list(command) if command else [self.agy_bin, "acp", "--disable-telemetry", *self.extra_args]
        self._proc: subprocess.Popen[str] | None = None
        self._write_lock = threading.Lock()
        self._next_id = 0
        self._pending: dict[int, Callback] = {}
        self._stderr: list[str] = []

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self) -> None:
        if self.alive:
            return
        self._proc = subprocess.Popen(
            self.command,
            cwd=self.cwd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            start_new_session=True,
        )
        threading.Thread(target=self._read, daemon=True, name="acp-read").start()
        threading.Thread(target=self._drain, daemon=True, name="acp-stderr").start()

    def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            proc.stdin.close()  # type: ignore[union-attr]
        except Exception:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            proc.kill()

    def _write(self, msg: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise AcpError("agy acp is not running")
        line = json.dumps(msg, ensure_ascii=False) + "\n"
        with self._write_lock:
            proc.stdin.write(line)
            proc.stdin.flush()

    def request(self, method: str, params: dict[str, Any], callback: Callback | None = None) -> int:
        """Send a request. `callback(msg)` later gets the whole response (result or error)."""
        with self._write_lock:
            self._next_id += 1
            rid = self._next_id
            if callback is not None:
                self._pending[rid] = callback
        self._write({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        return rid

    def notify(self, method: str, params: dict[str, Any]) -> None:
        self._write({"jsonrpc": "2.0", "method": method, "params": params})

    def respond(self, rid: Any, result: dict[str, Any]) -> None:
        self._write({"jsonrpc": "2.0", "id": rid, "result": result})

    def respond_error(self, rid: Any, code: int, message: str) -> None:
        self._write({"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}})

    def _read(self) -> None:
        proc = self._proc
        assert proc is not None and proc.stdout is not None
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if "method" not in msg and "id" in msg:
                cb = self._pending.pop(msg["id"], None)
                if cb is not None:
                    try:
                        cb(msg)
                    except Exception:  # a bad callback must not kill the reader
                        pass
                continue
            try:
                self.on_message(msg)
            except Exception:
                pass
        rc = proc.wait()
        for cb in list(self._pending.values()):
            try:
                cb({"error": {"code": -32000, "message": "agy acp exited"}})
            except Exception:
                pass
        self._pending.clear()
        if self.on_exit is not None:
            self.on_exit(rc, "\n".join(self._stderr[-20:]))

    def _drain(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        for line in proc.stderr:
            self._stderr.append(line.rstrip())
            if len(self._stderr) > 200:
                del self._stderr[:100]
