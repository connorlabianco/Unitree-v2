"""Reproducible synthetic workload; never reads or writes real capture data."""
from __future__ import annotations

import argparse
from contextlib import closing
import datetime as dt
import hashlib
import json
import platform
import sqlite3
import statistics
import tempfile
import time
from pathlib import Path

import pyarrow as pa
import pyarrow.dataset as ds
from analytics.lake import SCHEMA, dataset, lake_files, write_partition
from analytics.refresh import HERE, require, write_json

COLS=("snapshot_date","subject_code","quarter_code","course_offerings","enrollments","seats")
SQL="""SELECT snapshot_date,subject_code,quarter_code,COUNT(*),SUM(enrolled_total),SUM(reported_seats)
       FROM capacity {where} GROUP BY snapshot_date,subject_code,quarter_code ORDER BY 1,2,3"""


def synthetic_table(day_index, count):
    # Entirely artificial keys and arithmetic seat counts. No UCSB course IDs.
    rows=[]
    for i in range(count):
        subject=f"SYN{i%24:02d}"
        seats=0 if i%97==0 else 20+(i*7)%180
        enrollment=(i*13+day_index*3)%(seats+8) if seats else 0
        rows.append((f"{subject} {i:05d}","20991",subject,"upper","Synthetic quarter",
                    1,enrollment,seats,enrollment if seats else 0,int(seats==0),
                    int(seats>0 and enrollment>seats),0,int(seats>0 and enrollment>=seats),
                    max(seats-enrollment,0),int(seats>0 and enrollment>=seats)))
    return pa.Table.from_arrays([pa.array(col,type=f.type) for f,col in zip(SCHEMA,zip(*rows),strict=True)],schema=SCHEMA)


def measure(fn,repeats):
    baseline=fn()  # warm up and verify every timed result
    times=[]
    for _ in range(repeats):
        t=time.perf_counter()
        actual=fn()
        times.append(time.perf_counter()-t)
        require(actual==baseline,"Nondeterministic benchmark result")
    return baseline,round(statistics.median(times)*1000,3)


def arrow_query(data,date):
    table=data.to_table(columns=["snapshot_date","subject_code","quarter_code","course_id","enrolled_total","reported_seats"],
                        filter=ds.field("snapshot_date")==date if date else None)
    agg=table.group_by(["snapshot_date","subject_code","quarter_code"]).aggregate([
        ("course_id","count"),("enrolled_total","sum"),("reported_seats","sum")])
    return sorted(zip(*(col.to_pylist() for col in agg.columns)))


def benchmark(days, courses, repeats, spark_enabled=False):
    require(1<=days<=366 and 1<=courses<=20000 and 1<=repeats<=20,"Benchmark size out of bounds")
    dates=[(dt.date(2020,1,1)+dt.timedelta(days=i)).isoformat() for i in range(days)]
    output={"dataset":"SYNTHETIC_ONLY","days":days,"courses_per_day":courses,"rows":days*courses,
            "warmup_runs":1,"timed_runs":repeats,"platform":platform.platform(),"python":platform.python_version(),
            "pyarrow":pa.__version__,"sqlite":sqlite3.sqlite_version,"cases":{}}
    # Temporary, separate directories; never writes synthetic observations to the operational lake.
    with tempfile.TemporaryDirectory(prefix="synthetic-",dir=HERE/"output") as temp:
        folder=Path(temp)
        lake=folder/"lake"
        with closing(sqlite3.connect(folder/"synthetic.sqlite")) as con:
            con.execute("CREATE TABLE capacity (snapshot_date TEXT, subject_code TEXT, quarter_code TEXT, enrolled_total INTEGER, reported_seats INTEGER)")
            for i,date in enumerate(dates):
                t=synthetic_table(i,courses)
                digest=hashlib.sha256(f"synthetic-v1:{date}:{courses}".encode()).hexdigest()
                write_partition(lake,date,t,digest)
                cols=[t[k].to_pylist() for k in ("subject_code","quarter_code","enrolled_total","reported_seats")]
                con.executemany("INSERT INTO capacity VALUES(?,?,?,?,?)",((date,*r) for r in zip(*cols)))
            con.execute("CREATE INDEX ix_date ON capacity(snapshot_date)")
            con.commit()
            data=dataset(lake)
            output["parquet_bytes"]=sum(p.stat().st_size for p in lake.rglob("*.parquet"))
            output["sqlite_bytes"]=(folder/"synthetic.sqlite").stat().st_size
            output["storage_note"]="SQLite contains only query columns; Parquet contains all fact columns. Sizes are not an equivalent compression comparison."
            spark=None
            try:
                if spark_enabled:
                    from pyspark.sql import SparkSession
                    spark=(SparkSession.builder.master("local[2]").appName("UniTreeSyntheticBenchmark")
                           .config("spark.ui.enabled","false").config("spark.sql.shuffle.partitions","4").getOrCreate())
                    spark.read.option("basePath",lake.resolve().as_posix()).parquet(*[p.resolve().as_posix() for p in lake_files(lake)]).createOrReplaceTempView("capacity")
                    output["spark_version"]=spark.version
                for name,date in (("all_dates",None),("one_date",dates[-1])):
                    where="WHERE snapshot_date=?" if date else ""
                    expected,sqlite_ms=measure(lambda:con.execute(SQL.format(where=where),(date,) if date else ()).fetchall(),repeats)
                    got,arrow_ms=measure(lambda:arrow_query(data,date),repeats)
                    require(expected==got,"SQLite and Arrow results differ")
                    case=dict(result_groups=len(got),sqlite_median_ms=sqlite_ms,arrow_median_ms=arrow_ms,
                              parquet_fragments=len(list(data.get_fragments(filter=ds.field("snapshot_date")==date if date else None))),
                              reconciled=True)
                    if spark is not None:
                        query=SQL.format(where=f"WHERE snapshot_date='{date}'" if date else "")
                        def spark_query():
                            return [(str(r[0]),*tuple(r)[1:]) for r in spark.sql(query).collect()]
                        spark_rows,spark_ms=measure(spark_query,repeats)
                        require(spark_rows==expected,"Spark and SQLite benchmark results differ")
                        case["spark_median_ms"]=spark_ms
                    output["cases"][name]=case
            finally:
                if spark is not None:
                    spark.stop()
    return output


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--days",type=int,default=60)
    p.add_argument("--courses",type=int,default=2312)
    p.add_argument("--repeats",type=int,default=5)
    p.add_argument("--spark",action="store_true")
    a=p.parse_args()
    (HERE/"output").mkdir(exist_ok=True)
    result=benchmark(a.days,a.courses,a.repeats,a.spark)
    write_json(HERE/"output/synthetic_benchmark.json",result)
    print(json.dumps(result,indent=2))


if __name__=="__main__":
    main()
