from __future__ import annotations

import importlib.util
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from analytics.history import ingest_capture, sqlite_open
from analytics.lake import export_archive
from analytics.spark_history import validate
from test_history import synthetic_capture


@unittest.skipUnless(importlib.util.find_spec("pyspark"), "Optional PySpark not installed")
class SparkHistoryTests(unittest.TestCase):
    def test_multi_day_cross_engine_reconciliation(self):
        from pyspark.sql import SparkSession
        spark=(SparkSession.builder.master("local[2]").appName("UniTreeSparkTest")
               .config("spark.ui.enabled","false").config("spark.sql.shuffle.partitions","2").getOrCreate())
        try:
            with tempfile.TemporaryDirectory() as d:
                path=Path(d)
                archive=path/"history.sqlite"
                with closing(sqlite_open(archive)) as con:
                    ingest_capture(con,synthetic_capture("2026-12-17",{"CMPSC 101":(8,10),"CMPSC 102":(16,40)}))
                    ingest_capture(con,synthetic_capture("2026-12-19",{"CMPSC 101":(10,10),"CMPSC 103":(0,0)}))
                    ingest_capture(con,synthetic_capture("2026-12-20",{"CMPSC 101":(20,20)},term="20272"))
                export_archive(archive,path/"lake")
                result=validate(spark,path/"lake",archive)
                self.assertEqual(result["v_course_observation_changes"],5)
                self.assertEqual(result["v_daily_term_capacity"],3)
        finally:
            spark.stop()


if __name__=="__main__":
    unittest.main()
