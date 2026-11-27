"""Background jobs for long-running service methods.

A Pyro5 call that trains for hours would hold the client's connection the
whole time. ``JobRunner`` runs the work in a thread and hands back a job id;
the client polls ``job_status``. One job at a time per runner by default, so
two pretraining runs never fight over the same GPU.

A job function may take a ``report`` argument (``with_progress=True``):
``report(step=10, loss=2.3)`` merges fields into the job's ``progress`` and
returns True once a client has asked for the job to be cancelled, so a
training callback can stop cleanly.

Idea from Gideon's pretrain_service (start_pretrain_job / get_job_status);
implementation by Beck, 2026-11-26; progress and cancellation by Luther,
2026-11-27 (Gideon's version tracked progress, but its callback looked the
job table up on the wrong object and crashed on the first log line).
"""

from __future__ import annotations

import threading
import time
import traceback
import uuid
from typing import Callable

from .serialization import to_jsonable


class JobRunner:
    def __init__(self, max_concurrent: int = 1, keep: int = 50) -> None:
        self._jobs: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._slots = threading.BoundedSemaphore(max_concurrent)
        self._keep = keep

    def start(self, name: str, fn: Callable, with_progress: bool = False) -> dict:
        job_id = f"{name}-{uuid.uuid4().hex[:8]}"
        job = {"job_id": job_id, "name": name, "status": "queued", "created_at": time.time(),
               "started_at": None, "finished_at": None, "result": None, "error": None,
               "progress": {}, "cancel_requested": False}
        with self._lock:
            self._jobs[job_id] = job
            self._trim()

        def report(**fields) -> bool:
            with self._lock:
                job["progress"].update(to_jsonable(fields))
                job["progress"]["updated_at"] = time.time()
                return job["cancel_requested"]

        def worker() -> None:
            with self._slots:
                if job["cancel_requested"]:
                    job.update(status="cancelled", finished_at=time.time())
                    return
                job.update(status="running", started_at=time.time())
                try:
                    result = fn(report) if with_progress else fn()
                    job["result"] = to_jsonable(result)
                    job["status"] = "cancelled" if job["cancel_requested"] else "completed"
                except Exception as exc:  # reported to the client through job_status
                    job["error"] = f"{type(exc).__name__}: {exc}"
                    job["traceback"] = traceback.format_exc(limit=5)
                    job["status"] = "failed"
                finally:
                    job["finished_at"] = time.time()

        threading.Thread(target=worker, name=job_id, daemon=True).start()
        return {"job_id": job_id, "status": job["status"]}

    def status(self, job_id: str) -> dict:
        with self._lock:
            if job_id not in self._jobs:
                raise KeyError(f"[unknown_job] {job_id}")
            return to_jsonable(dict(self._jobs[job_id]))

    def cancel(self, job_id: str) -> dict:
        """Ask a job to stop. Queued jobs never start; running jobs stop at their next progress report."""
        with self._lock:
            if job_id not in self._jobs:
                raise KeyError(f"[unknown_job] {job_id}")
            self._jobs[job_id]["cancel_requested"] = True
        return self.status(job_id)

    def list(self) -> list[dict]:
        with self._lock:
            return [to_jsonable({k: j[k] for k in ("job_id", "name", "status", "created_at", "finished_at")})
                    for j in self._jobs.values()]

    def wait(self, job_id: str, timeout: float | None = None) -> dict:
        deadline = None if timeout is None else time.time() + timeout
        while self.status(job_id)["status"] in ("queued", "running"):
            if deadline is not None and time.time() > deadline:
                break
            time.sleep(0.05)
        return self.status(job_id)

    def _trim(self) -> None:
        done = [k for k, j in self._jobs.items() if j["status"] in ("completed", "failed", "cancelled")]
        for k in done[: max(0, len(self._jobs) - self._keep)]:
            del self._jobs[k]
