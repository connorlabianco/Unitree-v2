"""Append audited daily history to a local, dedicated PostgreSQL schema.

Never modifies the phase-one unitree_analytics schema or reads DATABASE_URL.
"""
from __future__ import annotations

import argparse
import sqlite3
from contextlib import closing
from pathlib import Path

from analytics.history import DEFAULT_DB, SCHEMA, TABLES, audit_date
from analytics.refresh import require


def sync_history(archive: Path, *, host: str, port: int, user: str):
    require(host in ("127.0.0.1", "localhost", "::1"), "Only a local dedicated analytics database is supported")
    import psycopg

    with closing(sqlite3.connect(archive.resolve().as_uri()+"?mode=ro", uri=True)) as source:
        dates = [r[0] for r in source.execute("SELECT snapshot_date FROM dim_capture ORDER BY snapshot_date")]
        require(dates, "Archive contains no captures")
        # Only audited inputs enter the target. The local archive remains untouched.
        captures = [audit_date(source, date) for date in dates]
        with psycopg.connect(host=host, port=port, dbname="unitree_analytics", user=user, connect_timeout=5) as target:
            require(target.execute("SELECT current_database()").fetchone()[0] == "unitree_analytics",
                    "Refusing writes outside dedicated analytics database")
            target.execute("SELECT pg_advisory_xact_lock(280114935)")
            target.execute("CREATE SCHEMA IF NOT EXISTS unitree_history")
            target.execute("SET LOCAL search_path TO unitree_history, pg_catalog")
            schema = SCHEMA.read_text().replace("CREATE VIEW ", "CREATE OR REPLACE VIEW ")
            for statement in schema.split(";"):
                if statement.strip():
                    target.execute(statement)
            inserted = unchanged = 0
            for cap in captures:
                old = target.execute("SELECT payload_sha256 FROM dim_capture WHERE snapshot_date=%s", (cap.date,)).fetchone()
                if old:
                    existing = audit_date(target, cap.date, "%s")
                    require(existing.digest == cap.digest, f"Conflicting PostgreSQL capture for {cap.date}")
                    unchanged += 1
                    continue
                target.execute("INSERT INTO dim_capture VALUES (%s,%s,%s,%s,%s,%s,%s)", cap.metadata)
                for table, rows in zip(TABLES, cap.rows, strict=True):
                    with target.cursor() as cur:
                        cur.executemany(f"INSERT INTO {table} VALUES ({','.join(['%s']*len(rows[0]))})", rows)
                require(audit_date(target, cap.date, "%s").digest == cap.digest, f"PostgreSQL reconciliation failed for {cap.date}")
                inserted += 1
            # After an append, audit every stored date (including previous captures).
            target_dates = target.execute("SELECT snapshot_date FROM dim_capture ORDER BY snapshot_date").fetchall()
            for (date,) in target_dates:
                audit_date(target, date, "%s")
    return inserted, unchanged


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=DEFAULT_DB)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5432)
    parser.add_argument("--user", default="postgres")
    args = parser.parse_args()
    added, skipped = sync_history(args.archive, host=args.host, port=args.port, user=args.user)
    print(f"Committed history: {added} new capture(s), {skipped} unchanged capture(s)")


if __name__ == "__main__":
    main()
