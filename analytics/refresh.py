"""Build a deterministic, validated analytics snapshot from public site exports.

Run from the repository root: python -m analytics.refresh
No API key, network requests, production database or third-party dependency.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
from pathlib import Path

from unitree.ids import QNAME, level_band, split_id

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
TABLES = ("dim_course", "dim_term", "fact_capacity", "fact_fill_history")
EXPORTS = {
    "dim_course": "course_id",
    "dim_term": "quarter_code",
    "fact_capacity": "quarter_code, course_id",
    "fact_fill_history": "course_id",
    "v_capacity_by_subject": "quarter_code, subject_code, level_band",
    "v_course_pressure": "quarter_code, course_id",
    "v_history_by_subject": "subject_code, level_band",
}


def require(condition, message: str):
    if not condition:
        raise ValueError(message)


def strict_int(value, label: str) -> int:
    require(type(value) is int and value >= 0, f"{label}: expected non-negative integer, got {value!r}")
    return value


def course_key(cid: str):
    require(isinstance(cid, str) and bool(re.fullmatch(r"[A-Z0-9&][A-Z0-9& .'-]* [A-Z0-9-]+", cid)),
            f"Unexpected course ID: {cid!r}")
    subject, number = split_id(cid)
    require(f"{subject} {number}" == cid, f"Noncanonical course ID: {cid}")
    return subject, number


def term_key(code: str):
    require(isinstance(code, str) and bool(re.fullmatch(r"[0-9]{4}[1-4]", code)),
            f"Invalid quarter code: {code!r}")
    year, q = int(code[:4]), int(code[-1])
    return code, year, q, f"{QNAME[q]} {year}"


def load_json(path: Path, lineage: dict, label: str):
    data = path.read_bytes()
    lineage[label] = hashlib.sha256(data).hexdigest()
    def unique(pairs):
        out = {}
        for key, value in pairs:
            require(key not in out, f"{label}: duplicate JSON key {key!r}")
            out[key] = value
        return out
    return json.loads(data, object_pairs_hook=unique)


def read_sources(source: Path, report: Path | None):
    lineage = {}
    manifest = load_json(source / "manifest.json", lineage, "site/data/manifest.json")
    schedule = load_json(source / "schedule.json", lineage, "site/data/schedule.json")
    index = load_json(source / "courses/index.json", lineage, "site/data/courses/index.json")
    shards = {}
    for path in sorted((source / "courses").glob("*.json")):
        if path.name in ("index.json", "search_text.json"):
            continue
        records = load_json(path, lineage, f"site/data/courses/{path.name}")
        require(not shards.keys() & records.keys(), f"Duplicate course in {path.name}")
        shards.update(records)
    indexed = [row[0] for row in index]
    require(len(indexed) == len(set(indexed)), "Duplicate course in site index")
    require(set(indexed) == shards.keys(), "Index and course shards disagree")
    require(len(indexed) == manifest["courses"]["n_courses"], "Course manifest count mismatch")
    report_data = load_json(report, lineage, "reports/schedule.json") if report else None
    return manifest, schedule, shards, report_data, lineage


def normalize(schedule, shards):
    as_of = schedule["as_of"]
    require(dt.date.fromisoformat(as_of).isoformat() == as_of, "Invalid schedule snapshot date")
    published, history = schedule["published"], schedule["fill"]
    require(bool(published), "Schedule contains no published terms")
    require(set(schedule["classes"]) == {c for rows in published.values() for c in rows},
            "Schedule classes and published course IDs disagree")
    all_ids = sorted(set(shards) | set(history) | set(schedule["classes"]))
    rows = {table: [] for table in TABLES}
    for cid in all_ids:
        subject, number = course_key(cid)
        rec = shards.get(cid)
        status = "not_in_export" if rec is None else "noncatalog" if rec.get("nc") else "catalog"
        title = (rec or {}).get("t") or schedule["classes"].get(cid, [None])[0] or None
        deps = (rec or {}).get("dep")
        direct, transitive = (None, None) if deps is None else deps
        if deps is not None:
            strict_int(direct, f"{cid} direct dependents")
            strict_int(transitive, f"{cid} transitive dependents")
            require(direct <= transitive, f"{cid}: inconsistent dependency counts")
        rows["dim_course"].append((cid, subject, number, level_band(number), title, status, direct, transitive))

    for code, courses in sorted(published.items()):
        rows["dim_term"].append(term_key(code))
        require(bool(courses), f"{code}: no course offerings")
        for cid, lectures in sorted(courses.items()):
            require(isinstance(lectures, list) and bool(lectures), f"{cid}: missing lectures")
            enroll = seats = comparable = zero = over = closed = blocked = open_seats = 0
            for lecture in lectures:
                require(len(lecture) == 5, f"{cid}: invalid lecture record shape")
                # The other fields include names and meeting times. Never export them.
                e, cap, cl = lecture[2:]
                strict_int(e, f"{cid} enrollment")
                strict_int(cap, f"{cid} capacity")
                require(type(cl) is int and cl in (0, 1), f"{cid}: invalid closed flag")
                enroll += e
                seats += cap
                comparable += e if cap > 0 else 0
                zero += cap == 0
                over += cap > 0 and e > cap
                closed += cl
                blocked += bool(cl or (cap > 0 and e >= cap))
                open_seats += max(cap - e, 0) if not cl else 0
            n = len(lectures)
            rows["fact_capacity"].append(
                (cid, code, as_of, n, enroll, seats, comparable, zero, over, closed,
                 blocked, open_seats, int(blocked == n))
            )
    for cid, (full, observed, median) in sorted(history.items()):
        strict_int(full, f"{cid} full quarters")
        strict_int(observed, f"{cid} observed quarters")
        require(0 <= full <= observed and observed > 0, f"{cid}: invalid historical counts")
        require(type(median) in (int, float) and 0 <= median <= 1.2, f"{cid}: invalid historical median")
        rows["fact_fill_history"].append((cid, as_of, full, observed, median,
                                          int(observed >= 2 and full * 3 >= observed * 2)))
    return rows


def create_database(path: Path, rows):
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    try:
        con.executescript((HERE / "schema.sql").read_text())
        with con:
            for table in TABLES:
                width = len(con.execute(f"SELECT * FROM {table} LIMIT 0").description)
                placeholders = ",".join("?" for _ in range(width))
                con.executemany(f"INSERT INTO {table} VALUES ({placeholders})", rows[table])
        return con
    except BaseException:
        con.close()
        raise


def reconcile(con, schedule, report):
    """Check outputs against raw aggregates and the independently shipped schedule report."""
    require(con.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "SQLite integrity check failed")
    require(not list(con.execute("PRAGMA foreign_key_check")), "Foreign key check failed")
    summary = []
    for term, courses in sorted(schedule["published"].items()):
        flat = [lecture for ls in courses.values() for lecture in ls]
        expected = (len(courses), len(flat), sum(x[2] for x in flat), sum(x[3] for x in flat),
                    sum(x[2] for x in flat if x[3] > 0))
        got = con.execute("""SELECT COUNT(*), SUM(lecture_count), SUM(enrolled_total),
                                    SUM(reported_seats), SUM(enrolled_with_capacity)
                             FROM fact_capacity WHERE quarter_code = ?""", (term,)).fetchone()
        require(tuple(got) == expected, f"{term}: source-to-warehouse totals differ")
        # Verify the existing public report with its own undergraduate/closed-course definition.
        under = con.execute("""SELECT COUNT(*) n, SUM(f.all_full_or_closed) blocked,
                                      SUM(f.enrolled_total) en,
                                      SUM(f.enrolled_total * f.all_full_or_closed) blocked_en
                               FROM fact_capacity f JOIN dim_course c USING(course_id)
                               WHERE quarter_code = ? AND c.level_band IN ('lower','upper')""", (term,)).fetchone()
        if report is not None:
            require(report["as_of"] == schedule["as_of"], "Schedule and report dates differ")
            require(report["all_classes"][term] == expected[0], f"{term}: report all classes mismatch")
            require(report["published"][term] == under["n"], f"{term}: report undergraduate count mismatch")
            require(report["full_on_download_day"][term] == under["blocked"], f"{term}: report full count mismatch")
            if under["en"]:
                require(abs(report["share_of_enrollment_in_full_classes"][term] -
                            under["blocked_en"] / under["en"]) < 1e-9, f"{term}: report enrollment share mismatch")
        extras = con.execute("""SELECT SUM(zero_capacity_lectures) zero_capacity_lectures,
                  SUM(over_capacity_lectures) over_capacity_lectures,
                  SUM(all_full_or_closed) fully_blocked_offerings,
                  SUM(open_reported_seats) open_reported_seats
                FROM fact_capacity WHERE quarter_code = ?""", (term,)).fetchone()
        summary.append(dict(quarter_code=term, course_offerings=expected[0], lectures=expected[1],
                            enrollments=expected[2], reported_seats=expected[3],
                            enrollments_with_capacity=expected[4],
                            weighted_fill_rate=expected[4] / expected[3] if expected[3] else None,
                            undergraduate_offerings=under["n"], undergraduate_fully_blocked=under["blocked"],
                            **dict(extras)))
    h = con.execute("SELECT COUNT(*), SUM(usually_full), SUM(full_quarters), SUM(observed_quarters) FROM fact_fill_history").fetchone()
    require(h[0] == len(schedule["fill"]), "History course count mismatch")
    require(h[2] == sum(v[0] for v in schedule["fill"].values()) and
            h[3] == sum(v[1] for v in schedule["fill"].values()), "History totals do not reconcile")
    if report is not None:
        require(h[0] == report["courses_with_fill_history"] and h[1] == report["usually_fill"],
                "Historical counts disagree with report")
    return dict(terms=summary, history_courses=h[0], usually_full_courses=h[1],
                historical_full_course_quarters=h[2], historical_observed_course_quarters=h[3],
                schedule_report_reconciled=report is not None)


def export_csv(con, folder: Path):
    counts = {}
    for table, order in EXPORTS.items():
        cur = con.execute(f"SELECT * FROM {table} ORDER BY {order}")
        with (folder / f"{table}.csv").open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow([d[0] for d in cur.description])
            count = 0
            for row in cur:
                writer.writerow(row)
                count += 1
            counts[table] = count
    return counts


def write_json(path: Path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")


def digest_file(p: Path):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def verify_build(folder: Path):
    manifest = json.loads((folder / "build.json").read_text())
    for filename, expected in manifest["artifacts"].items():
        require(digest_file(folder / filename) == expected, f"Build artifact modified: {filename}")
    return manifest


def build(source: Path, report: Path | None, output: Path):
    manifest, schedule, shards, report_data, lineage = read_sources(source, report)
    inputs = {"source": lineage, "pipeline": {name: digest_file(HERE / name)
                                                for name in ("refresh.py", "schema.sql", "dashboard.py")},
              "course_id_helpers": digest_file(ROOT / "unitree/ids.py")}
    build_id = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()[:24]
    builds = output / "builds"
    builds.mkdir(parents=True, exist_ok=True)
    destination = builds / build_id
    if destination.exists():
        existing = verify_build(destination)
        require(existing["inputs"] == inputs and existing["build_id"] == build_id, "Build identity mismatch")
    else:
        stage = Path(tempfile.mkdtemp(prefix=".staging-", dir=builds))
        try:
            rows = normalize(schedule, shards)
            con = create_database(stage / "warehouse.sqlite", rows)
            try:
                checks = reconcile(con, schedule, report_data)
                counts = export_csv(con, stage)
                from analytics.dashboard import render
                render(con, stage / "dashboard.html", schedule["as_of"])
            finally:
                con.close()
            write_json(stage / "checks.json", checks)
            write_json(stage / "build.json", dict(
                build_id=build_id, as_of=schedule["as_of"], source_generated_utc=manifest["generated_utc"],
                inputs=inputs, row_counts=counts, validation=checks,
                artifacts={str(p.name): digest_file(p) for p in sorted(stage.iterdir()) if p.is_file()}
            ))
            try:
                stage.rename(destination)
            except OSError:
                if not destination.exists():
                    raise
                verify_build(destination)
        finally:
            if stage.exists():
                shutil.rmtree(stage)
    # Readers resolve the pointer first; it is replaced only after a complete build exists.
    with tempfile.NamedTemporaryFile(mode="w", dir=output, encoding="utf-8", delete=False) as f:
        json.dump({"build_id": build_id, "as_of": schedule["as_of"]}, f)
        pointer = Path(f.name)
    try:
        os.replace(pointer, output / "latest.json")
    finally:
        pointer.unlink(missing_ok=True)
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT / "site/data")
    parser.add_argument("--report", type=Path, default=ROOT / "reports/schedule.json")
    parser.add_argument("--no-report", action="store_true", help="skip independent report reconciliation (custom fixture only)")
    parser.add_argument("--output", type=Path, default=HERE / "output")
    args = parser.parse_args()
    start = time.perf_counter()
    path = build(args.source, None if args.no_report else args.report, args.output)
    print(f"Validated build: {path} ({time.perf_counter() - start:.3f}s)")
    print((path / "checks.json").read_text())


if __name__ == "__main__":
    main()
