"""Background jobs for long-running service methods.

A Pyro5 call that trains for hours would hold the client's connection the
whole time. ``JobRunner`` runs the work in a thread and hands back a job id;
the client polls ``job_status``. One job at a time per runner by default, so
two pretraining runs never fight over the same GPU.

Idea from Gideon's pretrain_service (start_pretrain_job / get_job_status);
implementation by Beck, 2026-11-26.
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

    def start(self, name: str, fn: Callable[[], object]) -> dict:
        job_id = f"{name}-{uuid.uuid4().hex[:8]}"
        job = {"job_id": job_id, "name": name, "status": "queued", "created_at": time.time(),
               "started_at": None, "finished_at": None, "result": None, "error": None}
        with self._lock:
            self._jobs[job_id] = job
            self._trim()

        def worker() -> None:
            with self._slots:
                job.update(status="running", started_at=time.time())
                try:
                    job["result"] = to_jsonable(fn())
                    job["status"] = "completed"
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
        done = [k for k, j in self._jobs.items() if j["status"] in ("completed", "failed")]
        for k in done[: max(0, len(self._jobs) - self._keep)]:
            del self._jobs[k]
