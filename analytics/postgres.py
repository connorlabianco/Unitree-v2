"""Load a validated local warehouse into a separate local PostgreSQL analytics database.

Requires psycopg (already in the UniTree requirements) and a database named unitree_analytics.
Never uses UniTree's DATABASE_URL, never touches public, never drops a schema.
"""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
from contextlib import closing
from pathlib import Path

from analytics.refresh import HERE, TABLES, EXPORTS, require, verify_build


def load_postgres(build: Path, *, host: str, port: int, user: str):
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("Only a local dedicated analytics database is supported")
    import psycopg

    verify_build(build)
    schema = (HERE / "schema.sql").read_text().replace("CREATE VIEW ", "CREATE OR REPLACE VIEW ")
    with closing(sqlite3.connect((build / "warehouse.sqlite").resolve().as_uri() + "?mode=ro", uri=True)) as source:
        with psycopg.connect(host=host, port=port, dbname="unitree_analytics", user=user,
                             connect_timeout=5) as target:
            # The literal dbname and separate schema are deliberate safety boundaries.
            require(target.execute("SELECT current_database()").fetchone()[0] == "unitree_analytics",
                    "Refusing to write outside the dedicated analytics database")
            target.execute("CREATE SCHEMA IF NOT EXISTS unitree_analytics")
            target.execute("SET LOCAL search_path TO unitree_analytics, pg_catalog")
            for statement in schema.split(";"):
                if statement.strip():
                    target.execute(statement)
            for table in reversed(TABLES):
                target.execute(f"DELETE FROM {table}")
            for table in TABLES:
                cur = source.execute(f"SELECT * FROM {table}")
                width = len(cur.description)
                with target.cursor() as pg:
                    pg.executemany(f"INSERT INTO {table} VALUES ({','.join(['%s'] * width)})", cur)
            # Compare every exported row (including derived KPI views), not just counts.
            for table, order in EXPORTS.items():
                sql = f"SELECT * FROM {table} ORDER BY {order}"
                expected = source.execute(sql).fetchall()
                actual = target.execute(sql).fetchall()
                require(len(expected) == len(actual), f"{table}: row count mismatch in PostgreSQL")
                # ORDER BY collation can differ between engines, so sort on primary/group key.
                key_indexes = [d[0] for d in source.execute(sql).description]
                indexes = [key_indexes.index(k.strip()) for k in order.split(",")]
                key = lambda r: tuple(r[i] for i in indexes)
                for a, b in zip(sorted(expected, key=key), sorted(actual, key=key), strict=True):
                    for x, y in zip(a, b, strict=True):
                        if isinstance(x, float):
                            require(y is not None and math.isclose(x, float(y), rel_tol=1e-7, abs_tol=1e-9),
                                    f"{table}: numeric discrepancy for {key(a)}")
                        else:
                            require(x == y, f"{table}: discrepancy for {key(a)}")
    # Connection context commits only after all cross-engine checks pass.


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=HERE / "output")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5432)
    parser.add_argument("--user", default="postgres")
    args = parser.parse_args()
    pointer = json.loads((args.output / "latest.json").read_text())
    require(len(pointer["build_id"]) == 24 and all(c in "0123456789abcdef" for c in pointer["build_id"]),
            "Invalid build ID")
    folder = args.output / "builds" / pointer["build_id"]
    load_postgres(folder, host=args.host, port=args.port, user=args.user)
    print(f"Committed and reconciled PostgreSQL analytics snapshot {folder.name}")


if __name__ == "__main__":
    main()
