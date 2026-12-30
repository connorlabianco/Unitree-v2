from __future__ import annotations

import datetime as dt
import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import pyarrow.dataset as ds
from analytics.collect import collect, exclusive_job
from analytics.history import ingest_capture, sqlite_open
from analytics.lake import dataset, export_archive, lake_files
from analytics.benchmark_history import benchmark
from analytics.refresh import HERE
from test_history import synthetic_capture


class LakeTests(unittest.TestCase):
    def test_partitions_replay_and_pruning(self):
        with tempfile.TemporaryDirectory() as d:
            output=Path(d)
            archive=output/"history.sqlite"
            lake=output/"lake"
            with closing(sqlite_open(archive)) as con:
                ingest_capture(con,synthetic_capture("2026-12-17",{"CMPSC 101":(8,10)}))
                self.assertEqual(export_archive(archive,lake),dict(inserted=1,unchanged=0,partitions=1,rows=1))
                first=lake_files(lake)[0]
                mtime=first.stat().st_mtime_ns
                ingest_capture(con,synthetic_capture("2026-12-19",{"CMPSC 101":(9,10),"CMPSC 102":(0,0)}))
                self.assertEqual(export_archive(archive,lake),dict(inserted=1,unchanged=1,partitions=2,rows=3))
                self.assertEqual(first.stat().st_mtime_ns,mtime)
                data=dataset(lake)
                filt=ds.field("snapshot_date")=="2026-12-19"
                self.assertEqual(len(list(data.get_fragments(filter=filt))),1)
                self.assertEqual(data.to_table(filter=filt)["enrolled_total"].to_pylist(),[9,0])
                self.assertEqual(export_archive(archive,lake)["unchanged"],2)
            with first.open("ab") as f:
                f.write(b"corrupt")
            with self.assertRaisesRegex(ValueError,"checksum mismatch"):
                export_archive(archive,lake)

    def test_local_collector_and_lock(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)
            with patch("analytics.collect.fetch_capture",side_effect=AssertionError("Unexpected API access")):
                a=collect(path)
                b=collect(path)
            self.assertEqual(a["capture_status"],"inserted")
            self.assertEqual(b["capture_status"],"unchanged")
            self.assertEqual(b["lake"]["unchanged"],1)
            self.assertEqual(b["network"],"none")
            self.assertEqual(len(list((path/"runs").glob("*.json"))),2)
            with exclusive_job(path/"collect.lock"):
                with self.assertRaisesRegex(RuntimeError,"already running"):
                    collect(path)
            self.assertFalse((path/"collect.lock").exists())

    def test_live_skip_and_failure_log(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)
            with patch("analytics.collect.fetch_capture",side_effect=RuntimeError("test secret")):
                with self.assertRaises(RuntimeError):
                    collect(path,fetch=True)
            log=json.loads(next((path/"runs").glob("*.json")).read_text())
            self.assertEqual(log["status"],"failed")
            self.assertNotIn("test secret",json.dumps(log))
            today=dt.date.today().isoformat()
            cap=synthetic_capture(today,{"CMPSC 101":(8,10)})
            with patch("analytics.collect.fetch_capture",return_value=cap) as mock:
                collect(path,fetch=True)
                result=collect(path,fetch=True)
            self.assertEqual(mock.call_count,1)
            self.assertEqual(result["network"],"skipped_existing_today")

    def test_small_synthetic_benchmark(self):
        (HERE/"output").mkdir(exist_ok=True)
        result=benchmark(3,24,2)
        self.assertEqual(result["dataset"],"SYNTHETIC_ONLY")
        self.assertEqual(result["rows"],72)
        self.assertTrue(result["cases"]["all_dates"]["reconciled"])
        self.assertEqual(result["cases"]["one_date"]["parquet_fragments"],1)


if __name__=="__main__":
    unittest.main()
