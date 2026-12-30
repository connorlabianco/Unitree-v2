"""Incrementally retain independently reconciled daily UniTree schedule captures.

Usage: python -m analytics.history [--all-builds]
The archive is local, append-only and independent of the phase-one current mart.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from analytics.refresh import HERE, ROOT, build, require, verify_build

TABLES = ("dim_course_capture", "dim_term_capture", "fact_capacity_capture")
ORDER = ("course_id", "quarter_code", "course_id, quarter_code")
SCHEMA = HERE / "history_schema.sql"
DEFAULT_DB = HERE / "output/history.sqlite"


@dataclass(frozen=True)
class Capture:
    date: str
    build_id: str
    schedule_sha256: str
    courses: tuple
    terms: tuple
    offerings: tuple

    @property
    def rows(self):
        return (self.courses, self.terms, self.offerings)

    @property
    def digest(self):
        payload = json.dumps(self.rows, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @property
    def metadata(self):
        return (self.date, self.build_id, self.schedule_sha256, self.digest, *map(len, self.rows))


def valid_id(s, width):
    return isinstance(s, str) and len(s) == width and all(x in "0123456789abcdef" for x in s)


def read_capture(folder: Path) -> Capture:
    manifest = verify_build(folder)
    require(valid_id(manifest["build_id"], 24) and folder.name == manifest["build_id"], "Invalid build identity")
    require(manifest["validation"]["schedule_report_reconciled"] is True,
            "Historical ingestion requires an independently reconciled schedule report")
    require("warehouse.sqlite" in manifest["artifacts"], "Warehouse missing from artifact checksums")
    date = manifest["as_of"]
    require(dt.date.fromisoformat(date).isoformat() == date, "Invalid capture date")
    sha = manifest["inputs"]["source"]["site/data/schedule.json"]
    require(valid_id(sha, 64), "Invalid schedule checksum")
    with closing(sqlite3.connect((folder / "warehouse.sqlite").resolve().as_uri() + "?mode=ro", uri=True)) as con:
        require(con.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "Source database integrity check failed")
        require(not list(con.execute("PRAGMA foreign_key_check")), "Source warehouse has orphan keys")
        courses = tuple((date, *r) for r in con.execute("""SELECT DISTINCT c.* FROM dim_course c
                      JOIN fact_capacity f USING (course_id) ORDER BY c.course_id"""))
        terms = tuple((date, *r) for r in con.execute("SELECT * FROM dim_term ORDER BY quarter_code"))
        offerings = tuple(con.execute("""SELECT snapshot_date, course_id, quarter_code, lecture_count,
              enrolled_total, reported_seats, enrolled_with_capacity, zero_capacity_lectures, over_capacity_lectures,
              closed_lectures, full_or_closed_lectures, open_reported_seats, all_full_or_closed
              FROM fact_capacity ORDER BY course_id, quarter_code"""))
        require(len(offerings) == manifest["row_counts"]["fact_capacity"], "Fact count differs from build manifest")
        got = list(con.execute("""SELECT quarter_code, COUNT(*), SUM(lecture_count), SUM(enrolled_total),
                     SUM(reported_seats), SUM(enrolled_with_capacity), SUM(all_full_or_closed),
                     SUM(open_reported_seats), SUM(zero_capacity_lectures), SUM(over_capacity_lectures)
                     FROM fact_capacity GROUP BY quarter_code ORDER BY quarter_code"""))
        expected = [tuple(term[k] for k in ("quarter_code", "course_offerings", "lectures", "enrollments",
                    "reported_seats", "enrollments_with_capacity", "fully_blocked_offerings",
                    "open_reported_seats", "zero_capacity_lectures", "over_capacity_lectures"))
                    for term in sorted(manifest["validation"]["terms"], key=lambda t: t["quarter_code"])]
        require(got == expected, "Source facts differ from independently reconciled totals")
    cap = Capture(date, manifest["build_id"], sha, courses, terms, offerings)
    validate_capture(cap)
    return cap


def validate_capture(c: Capture):
    require(dt.date.fromisoformat(c.date).isoformat() == c.date, "Invalid capture date")
    require(valid_id(c.build_id, 24) and valid_id(c.schedule_sha256, 64), "Invalid capture lineage")
    require(all(c.rows), "Empty capture")
    for rows, keys in zip(c.rows, (1, 1, 2), strict=True):
        require(all(r[0] == c.date for r in rows), "Mixed dates in capture")
        ids = [r[1:keys+1] for r in rows]
        require(ids == sorted(set(ids)), "Duplicate or unsorted capture keys")
    require({r[1] for r in c.courses} == {r[1] for r in c.offerings}, "Course dimension coverage mismatch")
    require({r[1] for r in c.terms} == {r[2] for r in c.offerings}, "Term dimension coverage mismatch")


def archive_rows(con, date, placeholder="?"):
    result = []
    for table, order in zip(TABLES, ORDER, strict=True):
        # Canonical Python sorting avoids differences in database locale collation.
        rows = con.execute(f"SELECT * FROM {table} WHERE snapshot_date = {placeholder} ORDER BY {order}", (date,)).fetchall()
        key_count = 2 if table == "fact_capacity_capture" else 1
        result.append(tuple(sorted(map(tuple, rows), key=lambda r: r[1:key_count+1])))
    return tuple(result)


def audit_date(con, date, placeholder="?"):
    meta = con.execute(f"SELECT * FROM dim_capture WHERE snapshot_date = {placeholder}", (date,)).fetchone()
    require(meta is not None, f"Capture {date} not present")
    rows = archive_rows(con, date, placeholder)
    archived = Capture(date, meta[1], meta[2], *rows)
    validate_capture(archived)
    require(tuple(meta) == archived.metadata, f"Capture {date} archive integrity mismatch")
    return archived


def sqlite_open(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=30)
    try:
        con.execute("PRAGMA foreign_keys = ON")
        # Existing immutable views are left in place. DDL runs before data transaction.
        con.executescript(SCHEMA.read_text().replace("CREATE VIEW ", "CREATE VIEW IF NOT EXISTS "))
        return con
    except BaseException:
        con.close()
        raise


def ingest_capture(con, capture: Capture):
    validate_capture(capture)
    con.execute("BEGIN IMMEDIATE")
    try:
        old = con.execute("SELECT payload_sha256 FROM dim_capture WHERE snapshot_date = ?", (capture.date,)).fetchone()
        if old:
            archived = audit_date(con, capture.date)
            require(archived.digest == capture.digest, f"Conflicting capture for {capture.date}: daily history is immutable")
            con.commit()
            return "unchanged"
        con.execute("INSERT INTO dim_capture VALUES (?,?,?,?,?,?,?)", capture.metadata)
        for table, rows in zip(TABLES, capture.rows, strict=True):
            marks = ",".join("?" for _ in rows[0])
            con.executemany(f"INSERT INTO {table} VALUES ({marks})", rows)
        audit_date(con, capture.date)
        require(not list(con.execute("PRAGMA foreign_key_check")), "Orphan keys after history load")
        con.commit()
        return "inserted"
    except BaseException:
        con.rollback()
        raise


def history_summary(con):
    cap = con.execute("SELECT COUNT(*), MIN(snapshot_date), MAX(snapshot_date), SUM(offering_count) FROM dim_capture").fetchone()
    series = con.execute("SELECT COUNT(*) FROM v_course_observation_changes WHERE previous_observed_date IS NOT NULL").fetchone()[0]
    return dict(captured_days=cap[0], first_capture=cap[1], last_capture=cap[2],
                recorded_course_term_observations=cap[3] or 0, comparable_course_observation_changes=series)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=HERE/"output", help="Phase-one validated builds directory")
    parser.add_argument("--archive", type=Path, default=DEFAULT_DB)
    parser.add_argument("--all-builds", action="store_true", help="Ingest every existing independently validated build")
    parser.add_argument("--audit", action="store_true", help="Audit all stored captures without ingesting")
    parser.add_argument("--refresh", action="store_true", help="Build current local exports before ingestion (no API calls)")
    args = parser.parse_args()
    # Never allow accidental replacement/alteration of a phase-one artifact.
    require(args.archive.resolve().name == "history.sqlite", "Archive file must be named history.sqlite")
    require("builds" not in args.archive.resolve().parts, "Archive must live outside immutable phase-one builds")
    require(not (args.audit and (args.refresh or args.all_builds)), "--audit cannot be combined with ingestion options")
    if args.audit:
        require(args.archive.is_file(), "Archive does not exist; ingest a capture first")
        with closing(sqlite3.connect(args.archive.resolve().as_uri()+"?mode=ro", uri=True)) as con:
            require(con.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "Archive database integrity check failed")
            require(not list(con.execute("PRAGMA foreign_key_check")), "Archive has orphan keys")
            for (date,) in con.execute("SELECT snapshot_date FROM dim_capture ORDER BY snapshot_date"):
                audit_date(con, date)
            print("Archive audit passed")
            print(json.dumps(history_summary(con), indent=2))
        return
    if args.refresh:
        build(ROOT/"site/data", ROOT/"reports/schedule.json", args.output)
    if args.all_builds:
        folders = sorted(p for p in (args.output/"builds").iterdir() if p.is_dir() and valid_id(p.name,24))
        require(folders, "No validated builds found")
    else:
        pointer = json.loads((args.output/"latest.json").read_text())
        require(valid_id(pointer["build_id"],24), "Invalid latest build pointer")
        folders = [args.output/"builds"/pointer["build_id"]]
    # Preflight all input builds and same-day conflicts before writing.
    captures = sorted((read_capture(f) for f in folders), key=lambda c: (c.date, c.build_id))
    seen = {}
    for cap in captures:
        require(seen.setdefault(cap.date, cap.digest) == cap.digest,
                f"Conflicting input builds for {cap.date}")
    with closing(sqlite_open(args.archive)) as con:
        for cap in captures:
            if con.execute("SELECT 1 FROM dim_capture WHERE snapshot_date = ?", (cap.date,)).fetchone():
                require(audit_date(con, cap.date).digest == cap.digest,
                        f"Conflicting capture for {cap.date}: daily history is immutable")
        for cap in captures:
            print(f"{cap.date}: {ingest_capture(con, cap)} ({len(cap.offerings):,} offerings)")
        print(json.dumps(history_summary(con), indent=2))


if __name__ == "__main__":
    main()
