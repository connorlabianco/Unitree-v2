"""PySpark SQL analytics; reusable with a local SparkSession or a Databricks notebook."""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
from contextlib import closing
from pathlib import Path

from analytics.history import DEFAULT_DB
from analytics.lake import DEFAULT_LAKE, lake_files
from analytics.refresh import require

# Shared names match the existing phase-two SQLite analytical views.
AGG = """
    COUNT(*) AS course_offerings, SUM(lecture_count) AS lectures,
    SUM(enrolled_total) AS enrollments, SUM(reported_seats) AS reported_seats,
    SUM(enrolled_with_capacity) AS comparable_enrollments,
    CASE WHEN SUM(reported_seats)>0 THEN CAST(SUM(enrolled_with_capacity) AS DOUBLE)/SUM(reported_seats) END AS weighted_fill_rate,
    SUM(all_full_or_closed) AS fully_blocked_offerings,
    SUM(open_reported_seats) AS open_reported_seats,
    SUM(zero_capacity_lectures) AS zero_capacity_lectures,
    SUM(over_capacity_lectures) AS over_capacity_lectures
"""
QUERIES = {
    "v_daily_term_capacity": f"SELECT snapshot_date,quarter_code,quarter_label,{AGG} FROM capacity GROUP BY snapshot_date,quarter_code,quarter_label",
    "v_daily_subject_capacity": f"SELECT snapshot_date,quarter_code,subject_code,level_band,{AGG} FROM capacity GROUP BY snapshot_date,quarter_code,subject_code,level_band",
    "v_course_observation_changes": """
    WITH obs AS (
      SELECT snapshot_date,course_id,quarter_code,subject_code,level_band,
        enrolled_total,reported_seats,enrolled_with_capacity,
        CASE WHEN reported_seats>0 THEN CAST(enrolled_with_capacity AS DOUBLE)/reported_seats END AS weighted_fill_rate,
        all_full_or_closed,
        LAG(snapshot_date) OVER w AS previous_observed_date,
        LAG(enrolled_total) OVER w AS previous_enrollments,
        LAG(reported_seats) OVER w AS previous_reported_seats,
        LAG(CASE WHEN reported_seats>0 THEN CAST(enrolled_with_capacity AS DOUBLE)/reported_seats END) OVER w AS previous_fill_rate
      FROM capacity WINDOW w AS (PARTITION BY course_id,quarter_code ORDER BY snapshot_date)
    )
    SELECT *, enrolled_total-previous_enrollments AS enrollment_change,
      reported_seats-previous_reported_seats AS capacity_change,
      100.0*(weighted_fill_rate-previous_fill_rate) AS fill_change_percentage_points FROM obs
    """
}
KEYS = {
    "v_daily_term_capacity": ("snapshot_date","quarter_code"),
    "v_daily_subject_capacity": ("snapshot_date","quarter_code","subject_code","level_band"),
    "v_course_observation_changes": ("snapshot_date","course_id","quarter_code")
}


def frames(spark, parquet_paths, base_path):
    """Build lazy Spark DataFrames from validated files; paths also accept a lake URI."""
    from pyspark.sql import functions as F
    raw = spark.read.option("basePath", base_path).parquet(*parquet_paths)
    raw = raw.withColumn("snapshot_date", F.col("snapshot_date").cast("string"))
    raw.createOrReplaceTempView("capacity")
    return {name: spark.sql(query) for name, query in QUERIES.items()}


def equal_rows(got, expected, view):
    require(len(got)==len(expected), f"{view}: row count discrepancy")
    for index, (g,e) in enumerate(zip(got,expected,strict=True)):
        require(len(g)==len(e), f"{view}: column count difference")
        for x,y in zip(g,e,strict=True):
            if isinstance(y,float):
                require(x is not None and math.isclose(float(x),y,rel_tol=1e-10,abs_tol=1e-10),
                        f"{view}: value discrepancy at row {index}")
            else:
                require(x==y,f"{view}: value discrepancy at row {index}")


def validate(spark, lake, archive):
    files = lake_files(lake)
    outputs = frames(spark,[p.resolve().as_posix() for p in files],lake.resolve().as_posix())
    result = {}
    with closing(sqlite3.connect(archive.resolve().as_uri()+"?mode=ro",uri=True)) as con:
        for view, frame in outputs.items():
            order=KEYS[view]
            cur=con.execute(f"SELECT * FROM {view} ORDER BY {','.join(order)}")
            require(frame.columns==[c[0] for c in cur.description],f"{view}: column names/order mismatch")
            expected=cur.fetchall()
            got=[tuple(r) for r in frame.orderBy(*order).collect()]
            equal_rows(got,expected,view)
            result[view]=len(got)
    return result


def main():
    from pyspark.sql import SparkSession
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--lake",type=Path,default=DEFAULT_LAKE)
    p.add_argument("--archive",type=Path,default=DEFAULT_DB)
    a=p.parse_args()
    spark=(SparkSession.builder.master("local[2]").appName("UniTreeHistory")
           .config("spark.ui.enabled","false").config("spark.sql.shuffle.partitions","4").getOrCreate())
    try:
        print(json.dumps({"spark_version":spark.version,"reconciled_rows":validate(spark,a.lake,a.archive)},indent=2))
    finally:
        spark.stop()


if __name__=="__main__":
    main()
