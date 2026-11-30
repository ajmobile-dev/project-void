"""
Connections and migrations for the memory bank. Needs psycopg 3 only (no pool package).
"""

from __future__ import annotations

import hashlib
import queue
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row

MIGRATIONS = Path(__file__).resolve().parent / "migrations"
LOCK_KEY = 0x766F6964  # "void": one migration at a time


def clean(value: Any) -> Any:
    """Text PostgreSQL can store: no NUL characters, no lone surrogates. Recurses into dicts and lists."""
    if isinstance(value, str):
        return value.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, dict):
        return {clean(str(k)): clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    return value


class Database:
    """A small thread-safe pool. Every `with db.tx() as c:` is one transaction, durable when it ends."""

    def __init__(self, dsn: str, max_idle: int = 8, connect_timeout: int = 5):
        self.dsn, self._timeout = dsn, connect_timeout
        self._idle: "queue.LifoQueue[psycopg.Connection]" = queue.LifoQueue(max_idle)
        self._closed = threading.Event()

    def _connect(self) -> psycopg.Connection:
        return psycopg.connect(self.dsn, connect_timeout=self._timeout, row_factory=dict_row,
                               application_name="void-memory", keepalives_idle=30, keepalives_interval=10,
                               keepalives_count=3)

    def _take(self) -> psycopg.Connection:
        """An idle connection that still answers, else a new one."""
        while True:
            try:
                c = self._idle.get_nowait()
            except queue.Empty:
                return self._connect()
            try:
                c.execute("SELECT 1")
                c.rollback()
                return c
            except psycopg.Error:           # the server restarted or the link dropped while it was idle
                c.close()

    @contextmanager
    def tx(self):
        c = self._take()
        try:
            yield c
            c.commit()
        except BaseException:
            try:
                c.rollback()
            except psycopg.Error:
                pass
            raise
        finally:
            if c.closed or c.broken or self._closed.is_set():
                c.close()
            else:
                try:
                    self._idle.put_nowait(c)
                except queue.Full:
                    c.close()

    def close(self) -> None:
        self._closed.set()
        while True:
            try:
                self._idle.get_nowait().close()
            except queue.Empty:
                return


def migrate(dsn: str) -> list[int]:
    """Applies the migrations that are missing, all or nothing. Returns the versions applied now.
    Refuses to run if an applied migration file was edited afterwards: add a new file instead."""
    applied_now = []
    with psycopg.connect(dsn, connect_timeout=5) as c:
        c.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_KEY,))
        c.execute("CREATE TABLE IF NOT EXISTS public.memory_schema_version (version integer PRIMARY KEY, "
                  "checksum text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())")
        done = dict(c.execute("SELECT version, checksum FROM public.memory_schema_version").fetchall())
        for path in sorted(MIGRATIONS.glob("[0-9]*.sql")):
            version, sql = int(path.name.split("_")[0]), path.read_text(encoding="utf-8")
            checksum = hashlib.sha256(sql.encode()).hexdigest()
            if version in done:
                if done[version] != checksum:
                    raise RuntimeError(f"{path.name} changed after it was applied; add a new migration instead")
                continue
            c.execute(sql)
            c.execute("INSERT INTO public.memory_schema_version (version, checksum) VALUES (%s, %s)", (version, checksum))
            applied_now.append(version)
    return applied_now
