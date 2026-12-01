#!/usr/bin/env python3
"""Create feeds.census_places in PostgreSQL and bulk-load census_data_all_place.csv."""

import csv
import io
import sys
from pathlib import Path
import psycopg
from psycopg import sql

CSV_PATH = sys.argv[1]
DSN = "postgresql://void@0.0.0.0:5432/void"
SCHEMA = "feeds"
TABLE = "census_places"

TEXT_TYPES: dict[str, str] = {
    "geo_id": "VARCHAR(16) PRIMARY KEY",
    "place": "TEXT NOT NULL",
    "state": "TEXT NOT NULL",
    "state_fips": "CHAR(2) NOT NULL",
    "place_fips": "CHAR(5) NOT NULL",
    "place_geoid": "CHAR(7) NOT NULL UNIQUE",
    "display_name": "TEXT NOT NULL",
    "official_place_type": "TEXT NOT NULL",
    "census_funcstat": "CHAR(1) NOT NULL",
}

SUPPRESSED_TOKENS = {"", "N", "-", "**", "(X)"}


def clean_numeric(val: str) -> str:
    val = val.strip()
    if val in SUPPRESSED_TOKENS:
        return ""
    return val.replace(",", "").rstrip("+-")


def infer_schema(csv_path: Path) -> tuple[list[str], dict[str, str], list[list[str]]]:
    with open(csv_path, newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        cols = [h.strip().lower() for h in next(reader)]
        rows = list(reader)

    col_types: dict[str, str] = {}
    for idx, col in enumerate(cols):
        if col in TEXT_TYPES:
            col_types[col] = TEXT_TYPES[col]
            continue

        is_int = True
        for row in rows:
            val = clean_numeric(row[idx])
            if not val:
                continue
            try:
                int(val)
            except ValueError:
                float(val)
                is_int = False

        col_types[col] = "INTEGER" if is_int else "DOUBLE PRECISION"

    return cols, col_types, rows


def build_ddl(cols: list[str], col_types: dict[str, str]) -> list[sql.Composed]:
    col_defs = [
        sql.SQL("{} {}").format(sql.Identifier(c), sql.SQL(col_types[c]))
        for c in cols
    ]
    col_defs.append(sql.SQL("geoloc POINT"))

    table_id = sql.Identifier(SCHEMA, TABLE)
    return [
        sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(SCHEMA)),
        sql.SQL("DROP TABLE IF EXISTS {}").format(table_id),
        sql.SQL("CREATE TABLE {} (\n    {}\n)").format(
            table_id, sql.SQL(",\n    ").join(col_defs)
        ),
        sql.SQL("CREATE INDEX idx_census_places_state_city ON {} (state, display_name)").format(table_id),
        sql.SQL("CREATE UNIQUE INDEX idx_census_places_state_place ON {} (state, place)").format(table_id),
        sql.SQL("CREATE INDEX idx_census_places_geoloc ON {} USING GIST (geoloc)").format(table_id),
    ]


def main() -> None:
    cols, col_types, rows = infer_schema(CSV_PATH)
    ddl_statements = build_ddl(cols, col_types)

    buf = io.StringIO()
    writer = csv.writer(buf)
    text_idx = {i for i, c in enumerate(cols) if c in TEXT_TYPES}

    for row in rows:
        writer.writerow(
            row[i].strip() if i in text_idx else clean_numeric(row[i])
            for i in range(len(cols))
        )
    buf.seek(0)

    copy_stmt = sql.SQL("COPY {} ({}) FROM STDIN WITH (FORMAT csv, NULL '')").format(
        sql.Identifier(SCHEMA, TABLE),
        sql.SQL(", ").join(sql.Identifier(c) for c in cols),
    )

    with psycopg.connect(DSN) as conn:
        with conn.cursor() as cur:
            for stmt in ddl_statements:
                cur.execute(stmt)

            with cur.copy(copy_stmt) as copy:
                while chunk := buf.read(65536):
                    copy.write(chunk)

            cur.execute(sql.SQL("ANALYZE {}").format(sql.Identifier(SCHEMA, TABLE)))
        conn.commit()

    print(f"Loaded {len(rows):,} rows ({len(cols)} CSV columns + geoloc) into {SCHEMA}.{TABLE}.")


if __name__ == "__main__":
    main()