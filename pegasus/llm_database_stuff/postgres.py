"""PostgresService: parameterised queries against the project's PostgreSQL database.

Replaces custom_libs/pgdbConnector.py, a threading.Thread subclass that kept a
connection open, polled every 0.8 s, built SQL strings from callers and set
the session time zone to America/New_York for every connection. It also had
a hard-coded user/database (root/root, empty password).

Now:
* connection details come from BECK_PG_DSN or the libpq PG* variables;
* every value is a bound parameter (``%s``); callers cannot pass raw SQL to
  the read methods, and ``execute`` refuses multiple statements;
* writes are off unless ``PEGASUS_PG_ALLOW_WRITES=1``, because anyone who can
  reach the Pyro5 port could otherwise change the database;
* results are lists of dicts with JSON-safe values.

documents/llm_insert_test.sql (a manual INSERT test) is superseded by
``insert_rows``.

Author: Beck (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

import os
import re

from pegasus.common import BeckService, expose, service_method, to_jsonable

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}(\.[A-Za-z_][A-Za-z0-9_]{0,62})?$")
READ_ONLY = re.compile(r"^\s*(select|with|show|explain)\b", re.I)


def check_ident(name: str) -> str:
    if not IDENT.match(name):
        raise ValueError(f"[bad_identifier] {name!r}")
    return name


def single_statement(sql: str) -> str:
    body = sql.strip().rstrip(";")
    if ";" in body:
        raise ValueError("[bad_sql] one statement per call")
    return body


@expose
class PostgresService(BeckService):
    object_id = "pegasus.postgres"

    def __init__(self, dsn: str | None = None) -> None:
        super().__init__()
        self._dsn = dsn if dsn is not None else os.environ.get("BECK_PG_DSN", "")

    def _connect(self):
        import psycopg2

        return psycopg2.connect(self._dsn)

    @staticmethod
    def _writes_allowed() -> None:
        if os.environ.get("PEGASUS_PG_ALLOW_WRITES") != "1":
            raise PermissionError("[writes_disabled] set PEGASUS_PG_ALLOW_WRITES=1 on the service host")

    @service_method
    def query(self, sql: str, params: list | None = None, limit: int = 1000) -> list[dict]:
        """Run one read-only statement (SELECT/WITH/SHOW/EXPLAIN) with %s parameters."""
        body = single_statement(sql)
        if not READ_ONLY.match(body):
            raise PermissionError("[read_only] query() runs SELECT/WITH/SHOW/EXPLAIN only; use execute()")
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(body, params or [])
            cols = [d[0] for d in cur.description or []]
            rows = cur.fetchmany(max(1, min(limit, 100_000)))
        return [to_jsonable(dict(zip(cols, r, strict=True))) for r in rows]

    @service_method
    def execute(self, sql: str, params: list | None = None) -> dict:
        """Run one data-changing statement (needs PEGASUS_PG_ALLOW_WRITES=1)."""
        self._writes_allowed()
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(single_statement(sql), params or [])
            return {"rowcount": cur.rowcount}

    @service_method
    def call_function(self, function: str, args: list | None = None) -> list[dict]:
        """SELECT * FROM schema.function(%s, ...) (pgdbConnector.execute_function)."""
        args = args or []
        placeholders = ", ".join(["%s"] * len(args))
        return self.query(f"SELECT * FROM {check_ident(function)}({placeholders})", args)

    @service_method
    def insert_rows(self, table: str, rows: list[dict]) -> dict:
        """Insert rows (dicts with the same keys) in one statement (needs writes enabled)."""
        self._writes_allowed()
        if not rows:
            return {"inserted": 0}
        cols = list(rows[0])
        for c in cols:
            check_ident(c)
        if any(list(r) != cols for r in rows):
            raise ValueError("[bad_argument] all rows need the same keys in the same order")
        from psycopg2.extras import execute_values

        with self._connect() as conn, conn.cursor() as cur:
            execute_values(cur, f"INSERT INTO {check_ident(table)} ({', '.join(cols)}) VALUES %s",
                           [tuple(r[c] for c in cols) for r in rows])
            return {"inserted": cur.rowcount}

    @service_method
    def tables(self, schema: str = "public") -> list[dict]:
        """Tables and approximate row counts in a schema."""
        return self.query("SELECT relname AS table, n_live_tup AS approx_rows FROM pg_stat_user_tables "
                          "WHERE schemaname = %s ORDER BY relname", [schema])
