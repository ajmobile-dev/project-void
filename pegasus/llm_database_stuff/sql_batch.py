"""SqlBatchService: batched INSERT ... SELECT scripts for loading large text tables.

Generalises generic_stuff/generate_sql.py, which wrote an Oracle-hinted
``insert /*+ APPEND PARALLEL(...) */ ... offset N rows fetch first M rows
only`` statement per 500,000-row batch into /documents/load_sql.sql (the
``commit;`` lines went to the file but the statements went to stdout).

Now:

* the whole script goes to one file under the data root;
* ``dialect='postgres'`` (default) or ``'oracle'`` (the original hint);
* identifiers are validated, the start offset and batch size are arguments,
  and a commit is written after every ``commit_every`` batches.

Note: OFFSET paging re-scans the skipped rows, so later batches get slower.
For a very large load, ``keyset=True`` pages on an indexed key instead.

Author: Beck (Claude, Claude Code), 2026-11-26.
"""

from __future__ import annotations

import re

from pegasus.common import BeckService, expose, paths, service_method

QUALIFIED = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?$")
COLUMN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _check(name: str, pattern=QUALIFIED) -> str:
    if not pattern.match(name):
        raise ValueError(f"[bad_identifier] {name!r}")
    return name


def batch_statement(source: str, target: str, columns: list[str], start: int, batch: int,
                    dialect: str = "postgres", key: str | None = None, keyset: bool = False) -> str:
    cols = ", ".join(_check(c, COLUMN) for c in columns)
    _check(source), _check(target)
    if keyset:
        if not key:
            raise ValueError("[bad_argument] keyset paging needs key")
        _check(key, COLUMN)
        return (f"INSERT INTO {target} ({cols}) SELECT {cols} FROM {source} "
                f"WHERE {key} > {int(start)} AND {key} <= {int(start) + int(batch)};")
    order = f" ORDER BY {_check(key, COLUMN)}" if key else ""
    if dialect == "oracle":
        return (f"INSERT /*+ APPEND PARALLEL({target}, 4) */ INTO {target} ({cols}) SELECT {cols} FROM {source}"
                f"{order} OFFSET {int(start)} ROWS FETCH FIRST {int(batch)} ROWS ONLY;")
    if dialect == "postgres":
        return (f"INSERT INTO {target} ({cols}) SELECT {cols} FROM {source}{order} "
                f"OFFSET {int(start)} LIMIT {int(batch)};")
    raise ValueError("[bad_argument] dialect must be 'postgres' or 'oracle'")


def batch_script(source: str, target: str, total_rows: int, batch_size: int = 500_000, start: int = 0,
                 columns: list[str] | None = None, dialect: str = "postgres", key: str | None = None,
                 keyset: bool = False, commit_every: int = 1) -> list[str]:
    if batch_size <= 0 or total_rows < 0 or start < 0 or commit_every <= 0:
        raise ValueError("[bad_argument] sizes must be positive")
    lines, n = [], 0
    for offset in range(start, total_rows, batch_size):
        lines.append(batch_statement(source, target, columns or ["text"], offset,
                                     min(batch_size, total_rows - offset), dialect, key, keyset))
        n += 1
        if n % commit_every == 0:
            lines.append("COMMIT;")
    if not lines or lines[-1] != "COMMIT;":
        lines.append("COMMIT;")
    return lines


@expose
class SqlBatchService(BeckService):
    object_id = "pegasus.sql_batch"

    @service_method
    def preview(self, source: str, target: str, total_rows: int, batch_size: int = 500_000, start: int = 0,
                columns: list[str] | None = None, dialect: str = "postgres", key: str | None = None,
                keyset: bool = False, limit: int = 5) -> dict:
        """Batch count and the first few statements."""
        lines = batch_script(source, target, total_rows, batch_size, start, columns, dialect, key, keyset)
        stmts = [s for s in lines if s != "COMMIT;"]
        return {"batches": len(stmts), "first": stmts[:limit]}

    @service_method
    def write_script(self, output_file: str, source: str, target: str, total_rows: int,
                     batch_size: int = 500_000, start: int = 0, columns: list[str] | None = None,
                     dialect: str = "postgres", key: str | None = None, keyset: bool = False,
                     commit_every: int = 1) -> dict:
        """Write the full load script to a file under the data root."""
        lines = batch_script(source, target, total_rows, batch_size, start, columns, dialect, key, keyset,
                             commit_every)
        out = paths.resolve(output_file)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return {"output_file": str(out), "statements": sum(1 for s in lines if s != "COMMIT;")}
