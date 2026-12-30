from __future__ import annotations

import dataclasses
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from analytics.history import Capture, audit_date, history_summary, ingest_capture, read_capture, sqlite_open
from analytics.refresh import ROOT, build


def synthetic_capture(day, values, term="20271"):
    """Small synthetic test fixture; not a historical measurement."""
    courses = tuple((day, k, "CMPSC", k.split()[-1], "upper", "Synthetic course", "catalog", 1, 2)
                    for k in sorted(values))
    terms = ((day, term, int(term[:4]), int(term[-1]), "Synthetic term"),)
    facts = tuple((day, k, term, 1, e, cap, e if cap else 0, int(cap==0), int(cap>0 and e>cap),
                   0, int(cap>0 and e>=cap), max(cap-e,0), int(cap>0 and e>=cap))
                  for k, (e,cap) in sorted(values.items()))
    return Capture(day, "a"*24, "b"*64, courses, terms, facts)


class HistoryTests(unittest.TestCase):
    def test_incremental_capture_changes_and_gaps(self):
        with tempfile.TemporaryDirectory() as d, closing(sqlite_open(Path(d)/"history.sqlite")) as con:
            a = synthetic_capture("2026-12-17", {"CMPSC 101": (8,10), "CMPSC 102": (16,40)})
            b = synthetic_capture("2026-12-18", {"CMPSC 102": (20,40)})
            c = synthetic_capture("2026-12-20", {"CMPSC 101": (10,10), "CMPSC 103": (0,0)})
            # Backfill out of order. Window deltas still respect observation dates.
            for cap in (c,a,b):
                self.assertEqual(ingest_capture(con,cap),"inserted")
            self.assertEqual(ingest_capture(con,a),"unchanged")
            self.assertEqual(audit_date(con,a.date),a)
            self.assertEqual(history_summary(con)["recorded_course_term_observations"],5)
            delta = con.execute("""SELECT previous_observed_date,enrollment_change,capacity_change,
                 fill_change_percentage_points FROM v_course_observation_changes
                 WHERE course_id='CMPSC 101' AND snapshot_date='2026-12-20'""").fetchone()
            self.assertEqual(delta[:3],("2026-12-17",2,0))
            self.assertAlmostEqual(delta[3],20.0)
            first=con.execute("""SELECT previous_observed_date,weighted_fill_rate,enrollment_change
                 FROM v_course_observation_changes WHERE course_id='CMPSC 103'""").fetchone()
            self.assertEqual(first,(None,None,None))
            rate=con.execute("SELECT weighted_fill_rate FROM v_daily_term_capacity WHERE snapshot_date='2026-12-17'").fetchone()[0]
            self.assertAlmostEqual(rate,24/50) # weighted, not mean of 80% and 40%
            another=synthetic_capture("2026-12-21", {"CMPSC 101": (20,20)},term="20272")
            ingest_capture(con,another)
            self.assertIsNone(con.execute("""SELECT previous_observed_date FROM v_course_observation_changes
                WHERE quarter_code='20272'""").fetchone()[0])

    def test_conflict_and_rollback(self):
        with tempfile.TemporaryDirectory() as d, closing(sqlite_open(Path(d)/"history.sqlite")) as con:
            a=synthetic_capture("2026-12-17",{"CMPSC 101": (8,10)})
            ingest_capture(con,a)
            conflict=synthetic_capture(a.date,{"CMPSC 101": (9,10)})
            with self.assertRaisesRegex(ValueError,"Conflicting capture"):
                ingest_capture(con,conflict)
            self.assertEqual(audit_date(con,a.date),a)
            b=synthetic_capture("2026-12-18",{"CMPSC 101": (9,10)})
            wrong=list(b.offerings[0]); wrong[4]=-1
            with self.assertRaises(sqlite3.IntegrityError):
                ingest_capture(con,dataclasses.replace(b,offerings=(tuple(wrong),)))
            self.assertEqual(history_summary(con)["captured_days"],1)
            # A corrupted fact is detected on replay, not accepted on matching date alone.
            con.execute("UPDATE fact_capacity_capture SET enrolled_total=9 WHERE snapshot_date=?", (a.date,))
            con.commit()
            with self.assertRaisesRegex(ValueError,"integrity mismatch"):
                ingest_capture(con,a)

    def test_real_validated_build(self):
        with tempfile.TemporaryDirectory() as d:
            directory=Path(d)
            folder=build(ROOT/"site/data",ROOT/"reports/schedule.json",directory/"build")
            c=read_capture(folder)
            with closing(sqlite_open(directory/"history.sqlite")) as con:
                self.assertEqual(ingest_capture(con,c),"inserted")
                self.assertEqual(ingest_capture(con,c),"unchanged")
                self.assertEqual(history_summary(con)["captured_days"],1)
                self.assertEqual(history_summary(con)["recorded_course_term_observations"],len(c.offerings))
                self.assertEqual(history_summary(con)["comparable_course_observation_changes"],0)
                self.assertEqual(audit_date(con,c.date),c)
            # Checksum mismatch fails before archive creation or source mutation.
            with (folder/"fact_capacity.csv").open("a") as f:
                f.write("tampered")
            with self.assertRaisesRegex(ValueError,"Build artifact modified"):
                read_capture(folder)

    def test_no_report_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            folder=build(ROOT/"site/data",None,Path(d))
            with self.assertRaisesRegex(ValueError,"independently reconciled"):
                read_capture(folder)


if __name__ == "__main__":
    unittest.main()
