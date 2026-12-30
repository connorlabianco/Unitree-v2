"""Independent tests of the new analytics mart; also runnable without pytest."""
from __future__ import annotations

import copy
import csv
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from analytics.refresh import ROOT, build, create_database, normalize, read_sources, reconcile, verify_build


class AnalyticsTests(unittest.TestCase):
    def fixture(self):
        # A: mixed positive, zero and closed lecture. B: over capacity. C: zero and unknown.
        schedule = {
            "as_of": "2026-12-17",
            "published": {"20271": {
                "CMPSC 1": [[[], ["DO NOT EXPORT"], 90, 100, 0], [[], [], 10, 0, 0], [[], [], 5, 40, 1]],
                "CMPSC 2": [[[], [], 11, 10, 0]],
                "CH E 101": [[[], [], 2, 0, 0]],
                "CH E 102": [[[], [], 5, 10, 1]],
            }},
            "classes": {cid: [cid] for cid in ("CMPSC 1", "CMPSC 2", "CH E 101", "CH E 102")},
            "fill": {"CMPSC 1": [2, 3, 1.0], "CMPSC 3": [1, 1, 1.2], "CMPSC 2": [0, 2, 0.45]},
        }
        shards = {"CMPSC 1": {"t": "Programming", "dep": [1, 2]}, "CMPSC 3": {"nc": 1}}
        return schedule, shards

    def test_grain_and_weighted_fill(self):
        schedule, shards = self.fixture()
        with tempfile.TemporaryDirectory() as d:
            con = create_database(Path(d) / "fixture.sqlite", normalize(schedule, shards))
            try:
                a = con.execute("SELECT * FROM fact_capacity WHERE course_id='CMPSC 1'").fetchone()
                self.assertEqual((a["enrolled_total"], a["enrolled_with_capacity"], a["reported_seats"]),
                                 (105, 95, 140))
                self.assertEqual((a["open_reported_seats"], a["zero_capacity_lectures"], a["all_full_or_closed"]),
                                 (10, 1, 0))
                b = con.execute("SELECT * FROM v_course_pressure WHERE course_id='CMPSC 2'").fetchone()
                self.assertAlmostEqual(b["weighted_fill_rate"], 1.1)
                self.assertEqual(b["all_full_or_closed"], 1)
                c = con.execute("SELECT * FROM v_course_pressure WHERE course_id='CH E 101'").fetchone()
                self.assertIsNone(c["weighted_fill_rate"])
                self.assertEqual(c["all_full_or_closed"], 0)
                self.assertEqual(con.execute("SELECT open_reported_seats FROM fact_capacity WHERE course_id='CH E 102'").fetchone()[0], 0)
                subject = con.execute("SELECT * FROM v_capacity_by_subject WHERE subject_code='CMPSC'").fetchone()
                self.assertAlmostEqual(subject["weighted_fill_rate"], 106 / 150)
                self.assertNotAlmostEqual(subject["weighted_fill_rate"], (95 / 140 + 1.1) / 2)
                h = con.execute("SELECT * FROM v_history_by_subject WHERE subject_code='CMPSC'").fetchone()
                self.assertEqual((h["courses_with_history"], h["observed_course_quarters"], h["usually_full_courses"]), (3, 6, 1))
                self.assertAlmostEqual(h["historical_full_share"], 3 / 6)
                self.assertEqual(con.execute("SELECT COUNT(*) FROM dim_course").fetchone()[0], 5)
                self.assertEqual(con.execute("SELECT catalog_status FROM dim_course WHERE course_id='CMPSC 2'").fetchone()[0], "not_in_export")
                self.assertIsNone(con.execute("SELECT transitive_dependents FROM dim_course WHERE course_id='CMPSC 2'").fetchone()[0])
                checks = reconcile(con, schedule, None)
                self.assertEqual(checks["terms"][0]["enrollments"], 123)
                # The capacity table cannot contain duplicate keys.
                with self.assertRaises(sqlite3.IntegrityError):
                    con.execute("INSERT INTO fact_capacity SELECT * FROM fact_capacity LIMIT 1")
            finally:
                con.close()

    def test_malformed_data_rejected(self):
        schedule, shards = self.fixture()
        for mutate in (
            lambda s: s["published"]["20271"]["CMPSC 1"][0].__setitem__(3, -1),
            lambda s: s["published"]["20271"]["CMPSC 1"][0].__setitem__(2, True),
            lambda s: s["published"]["20271"]["CMPSC 1"][0].__setitem__(4, 2),
            lambda s: s["fill"].__setitem__("CMPSC 1", [4, 3, 1.0]),
            lambda s: s["classes"].pop("CMPSC 1"),
            lambda s: s.__setitem__("as_of", "2026-13-17"),
        ):
            broken = copy.deepcopy(schedule)
            mutate(broken)
            with self.assertRaises(ValueError):
                normalize(broken, shards)

    def test_report_mismatch_fails(self):
        _, schedule, shards, report, _ = read_sources(ROOT / "site/data", ROOT / "reports/schedule.json")
        with tempfile.TemporaryDirectory() as d:
            con = create_database(Path(d) / "db.sqlite", normalize(schedule, shards))
            try:
                bad = copy.deepcopy(report)
                bad["full_on_download_day"][next(iter(schedule["published"]))] += 1
                with self.assertRaisesRegex(ValueError, "report full count mismatch"):
                    reconcile(con, schedule, bad)
            finally:
                con.close()

    def test_real_snapshot_repeatable_and_fail_closed(self):
        source, report = ROOT / "site/data", ROOT / "reports/schedule.json"
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "output"
            first = build(source, report, out)
            manifest = verify_build(first)
            self.assertTrue(manifest["validation"]["schedule_report_reconciled"])
            self.assertEqual(manifest["row_counts"]["fact_capacity"], sum(report_data for report_data in
                             json.loads(report.read_text())["all_classes"].values()))
            self.assertEqual(manifest["row_counts"]["fact_fill_history"], json.loads(report.read_text())["courses_with_fill_history"])
            pointer = (out / "latest.json").read_bytes()
            self.assertEqual(first, build(source, report, out))
            self.assertEqual(pointer, (out / "latest.json").read_bytes())
            self.assertEqual(manifest, verify_build(first))
            second = build(source, report, Path(d) / "independent")
            self.assertEqual(manifest, verify_build(second))
            broken = Path(d) / "report.json"
            data = json.loads(report.read_text())
            data["usually_fill"] += 1
            broken.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "Historical counts disagree"):
                build(source, broken, out)
            self.assertEqual(pointer, (out / "latest.json").read_bytes())
            self.assertFalse(list((out / "builds").glob(".staging-*")))
            # No instructor, meeting time, room, grade or student columns in the BI exports.
            for path in first.glob("*.csv"):
                with path.open(encoding="utf-8-sig", newline="") as f:
                    cols = next(csv.reader(f))
                self.assertFalse(any(x in c for c in cols for x in ("instructor", "student", "room", "times", "grade")))
            html = (first / "dashboard.html").read_text()
            self.assertIn("Full or closed course offerings", html)
            self.assertIn("application/json", html)
            # Tamper evidence: the immutable build must not silently be reused.
            with (first / "dim_term.csv").open("a") as f:
                f.write("corrupt")
            with self.assertRaisesRegex(ValueError, "Build artifact modified"):
                build(source, report, out)
            self.assertEqual(pointer, (out / "latest.json").read_bytes())


if __name__ == "__main__":
    unittest.main()
