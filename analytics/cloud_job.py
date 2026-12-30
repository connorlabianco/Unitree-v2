"""One-shot remote job: recover canonical history, collect, verify, publish safely."""
from __future__ import annotations

import argparse
import json
import os
from contextlib import closing
from pathlib import Path

from analytics.cloud_fetch import campus_day, fetch_published
from analytics.cloud_store import R2, HISTORICAL_KEY, key_date, publish, restore
from analytics.historical_quarters import decode as decode_historical, public_summary
from analytics.history import audit_date, history_summary, ingest_capture, read_capture, sqlite_open
from analytics.lake import export_archive
from analytics.refresh import HERE, ROOT, build, require
from analytics.public_dashboard import render
from analytics.worker_site import stage_site


def run(output, mode, *, spark=False, postgres_port=None):
    output.mkdir(parents=True,exist_ok=True)
    archive=output/"history.sqlite"
    store=None
    if mode!="validate":
        store=R2()
        print(json.dumps({"restored_captures":restore(store,archive)}))
    with closing(sqlite_open(archive)) as con:
        dates=[r[0] for r in con.execute("SELECT snapshot_date FROM dim_capture ORDER BY snapshot_date")]
        if not dates:
            require(mode!="preview","No archived cloud captures; run seed first")
            cap=read_capture(build(ROOT/"site/data",ROOT/"reports/schedule.json",output/"seed_build"))
            ingest_capture(con,cap)
            dates=[cap.date]
        if mode=="collect":
            require(os.environ.get("UNITREE_LIVE_APPROVED")=="true",
                    "Live API collection disabled; confirm authorized free usage")
            today=campus_day().isoformat()
            require(dates[-1]<=today,"Archive contains a future capture")
            if today not in dates:
                prev=audit_date(con,dates[-1])
                cap=fetch_published(output,[r[1] for r in prev.terms])
                require(cap.date==today,"Capture date differs from job date")
                print(json.dumps({"capture_status":ingest_capture(con,cap),"snapshot_date":cap.date}))
            else:
                print(json.dumps({"capture_status":"unchanged","snapshot_date":today,"network":"skipped_existing_today"}))
        print(json.dumps(history_summary(con),indent=2))
    print(json.dumps({"lake":export_archive(archive,output/"lake")},indent=2))
    if spark:
        from analytics.spark_history import validate
        from pyspark.sql import SparkSession
        engine=SparkSession.builder.master("local[2]").appName("UniTreeCloud").config("spark.ui.enabled","false").config("spark.sql.shuffle.partitions","4").getOrCreate()
        try:
            print(json.dumps({"spark_version":engine.version,"reconciled_rows":validate(engine,output/"lake",archive)},indent=2))
        finally:
            engine.stop()
    if postgres_port is not None:
        from analytics.history_postgres import sync_history
        added,skipped=sync_history(archive,host="127.0.0.1",port=postgres_port,user="postgres")
        print(json.dumps({"postgres":{"inserted":added,"unchanged":skipped}}))
    if mode in ("seed","collect"):
        print(json.dumps({"r2":publish(store,archive,output/"lake")},indent=2))
    historical = None
    if store is not None:
        keys = sorted(k for k in store.items if HISTORICAL_KEY.fullmatch(k))
        if keys:
            payload = decode_historical(store.get(keys[-1]))
            require(payload["as_of"] == key_date(keys[-1]), "Historical object date/key mismatch")
            with closing(sqlite_open(archive)) as con:
                require(audit_date(con,payload["as_of"]).build_id == payload["build_id"],
                        "Historical source does not match the archived daily capture")
            historical = public_summary(payload)
            print(json.dumps({"historical_as_of":historical["as_of"],"historical_quarters":len(historical["quarters"])}))
    render(archive,output/"public",historical=historical)
    stage_site(ROOT/"site",output/"public",output/"worker_site")
    print("Integrated UniTree static site staged; no production deployment")


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--mode",choices=["validate","seed","collect","preview"],default="validate")
    p.add_argument("--output",type=Path,default=HERE/"output/cloud")
    p.add_argument("--spark",action="store_true")
    p.add_argument("--postgres-port",type=int)
    a=p.parse_args()
    run(a.output,a.mode,spark=a.spark,postgres_port=a.postgres_port)


if __name__=="__main__":
    main()
