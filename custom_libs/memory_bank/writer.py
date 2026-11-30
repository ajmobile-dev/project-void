"""
Write-behind for the memory bank (Andy, 2026-11-30): writes are handed off, not waited for.

    caller ──> local journal (one line, fsynced) ──> returns
                        └─> one background thread ──> PostgreSQL, in order, in batches ──> callback

  - Order is kept: a reply's final text can't reach the database before the reply's row.
  - Nothing is lost if the database is down, slow or restarted, or if the broker dies: what the database hasn't
    confirmed is in the journal and is sent again. Every write is safe to send twice.
  - on_done(op, error) runs on the background thread after the database confirmed the write (error None), or
    when it was refused for good. The bank uses it to embed an entry only once its row exists.
  - A write the database refuses (bad data, not a lost connection) goes to <journal>.rejected with the reason,
    so it can't block the ones behind it.
  - flush() waits until everything handed off so far is in the database. Reads call it first.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable, Optional

import psycopg

from .db import Database

Callback = Callable[[dict, Optional[Exception]], None]


def is_outage(e: BaseException) -> bool:
    """True when trying again can help: the connection, the server or a lock, not the data."""
    return isinstance(e, (psycopg.OperationalError, psycopg.InterfaceError, OSError)) and \
        not isinstance(e, (psycopg.errors.ProgramLimitExceeded,))


class AsyncWriter:
    def __init__(self, db: Database, apply: Callable[[Any, dict], None], journal: str | os.PathLike,
                 batch: int = 64, retry_s: float = 2.0, on_error: Optional[Callback] = None):
        """apply(connection, op) performs one op; ops are JSON-ready dicts."""
        self.db, self.apply, self.batch, self.retry_s, self.on_error = db, apply, batch, retry_s, on_error
        self.path = Path(journal)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.rejected = self.path.with_name(self.path.name + ".rejected")
        self._cv = threading.Condition()
        self._q: deque[tuple[int, dict, Optional[Callback]]] = deque()
        self._n = self._done = 0                # handed off / settled (confirmed or rejected)
        self._stop = False
        self.down_since: Optional[float] = None
        self.last_error = ""
        self._lock_file = open(self.path.with_name(self.path.name + ".lock"), "w")
        try:
            import fcntl
            fcntl.flock(self._lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)     # one broker per journal
        except ImportError:
            pass
        except OSError:
            self._lock_file.close()
            raise RuntimeError(f"{self.path} is in use by another broker") from None
        for op in self._unsent():
            self._n += 1
            self._q.append((self._n, op, None))
        self._f = open(self.path, "a", encoding="utf-8")
        self._thread = threading.Thread(target=self._run, name="memory-writer", daemon=True)
        self._thread.start()

    # --- the caller's side -------------------------------------------------------
    def submit(self, op: dict, on_done: Optional[Callback] = None) -> None:
        line = json.dumps(op, separators=(",", ":"), default=str) + "\n"      # ASCII: any text survives
        with self._cv:
            if self._stop:
                raise RuntimeError("the memory writer is closed")
            self._f.write(line)
            self._f.flush()
            os.fsync(self._f.fileno())
            self._n += 1
            self._q.append((self._n, op, on_done))
            self._cv.notify_all()

    def flush(self, timeout: float = 10.0) -> bool:
        with self._cv:
            upto = self._n
            return self._cv.wait_for(lambda: self._done >= upto, timeout)

    def status(self) -> dict:
        with self._cv:
            return {"waiting": self._n - self._done, "down_since": self.down_since, "last_error": self.last_error}

    def close(self, timeout: float = 5.0) -> bool:
        """Stops accepting writes and waits briefly. What is unsent stays in the journal for the next start."""
        flushed = self.flush(timeout)
        with self._cv:
            self._stop = True
            self._cv.notify_all()
        self._thread.join(timeout + self.db._timeout)
        if not self._thread.is_alive():
            self._f.close()
            self._lock_file.close()
        return flushed

    # --- the journal -------------------------------------------------------------
    def _unsent(self) -> list[dict]:
        if not self.path.exists():
            return []
        ops = []
        raw = self.path.read_bytes()
        for n, line in enumerate(raw.split(b"\n"), 1):
            if not line.strip():
                continue
            try:
                op = json.loads(line)
                if not isinstance(op, dict):
                    raise ValueError("not an object")
                ops.append(op)
            except ValueError:
                print(f"[memory] WARN {self.path.name}:{n}: skipping a half-written line", flush=True)
        if raw and not raw.endswith(b"\n"):         # so the next line doesn't join a half-written one
            with open(self.path, "ab") as f:
                f.write(b"\n")
        return ops

    def _settled(self, n: int) -> None:
        """Called with the lock held. The journal is emptied only when nothing is waiting (a crash before that
        sends some writes twice, which is harmless)."""
        self._done = n
        if self._done == self._n:
            self._f.truncate(0)
            os.fsync(self._f.fileno())
        self._cv.notify_all()

    def _reject(self, op: dict, e: Exception) -> None:
        print(f"[memory] ERROR the database refused a write ({op.get('op')}): {type(e).__name__}: {e}", flush=True)
        with open(self.rejected, "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": time.time(), "error": f"{type(e).__name__}: {e}", "op": op}, default=str) + "\n")
            f.flush()
            os.fsync(f.fileno())

    # --- the background thread -----------------------------------------------------
    def _run(self) -> None:
        while True:
            with self._cv:
                self._cv.wait_for(lambda: self._q or self._stop)
                if self._stop:
                    return
                jobs = [self._q[i] for i in range(min(self.batch, len(self._q)))]
            results = self._write(jobs)
            if results is None:                 # outage: nothing was written, try the same jobs again
                with self._cv:
                    self._cv.wait_for(lambda: self._stop, self.retry_s)
                continue
            with self._cv:
                for _ in results:
                    self._q.popleft()
                self._settled(jobs[len(results) - 1][0])
            for (_, op, on_done), error in zip(jobs, results):
                for callback in (on_done, self.on_error if error else None):
                    if callback:
                        try:
                            callback(op, error)
                        except Exception as e:      # a callback must never stop the writes behind it
                            print(f"[memory] WARN write callback failed: {type(e).__name__}: {e}", flush=True)

    def _write(self, jobs: list) -> Optional[list]:
        """One outcome per job, or None on an outage. The batch is one transaction; if any write is refused, the
        jobs are done one by one so only that one is set aside."""
        try:
            try:
                with self.db.tx() as c:
                    for _, op, _ in jobs:
                        self.apply(c, op)
                results: list = [None] * len(jobs)
            except Exception as e:
                if is_outage(e) or len(jobs) == 1:
                    raise
                results = []
                for job in jobs:
                    one = self._write([job])
                    if one is None:
                        return results or None
                    results += one
            self.down_since = None
            return results
        except Exception as e:
            self.last_error = f"{type(e).__name__}: {e}".strip()
            if is_outage(e):
                if self.down_since is None:
                    self.down_since = time.time()
                    print(f"[memory] WARN database unavailable, keeping writes in {self.path}: {self.last_error}", flush=True)
                return None
            self._reject(jobs[0][1], e)
            return [e]
