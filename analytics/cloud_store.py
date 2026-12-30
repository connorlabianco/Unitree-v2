"""Immutable capture and Parquet objects in a dedicated, private R2 bucket.

No cloud calls until the operator explicitly enables the bucket. A canonical
capture is committed first; its derived Parquet objects can be repaired on
replay. The local archive is reconstructed on ephemeral cloud runners.
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import io
import json
import os
import re
from contextlib import closing
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from analytics.history import Capture, audit_date, ingest_capture, sqlite_open, validate_capture
from analytics.lake import capture_table, export_archive
from analytics.refresh import HERE, require

PREFIX = "unitree/v1/"
MAX_BYTES = 1_000_000_000
MAX_OBJECTS = 3000
MAX_ITEM = 4 * 1024 * 1024
MAX_UNCOMPRESSED = 32 * 1024 * 1024
HISTORICAL_KEY = re.compile(r"unitree/v1/historical/(\d{4}-\d{2}-\d{2})\.json\.gz")
CAPTURE_KEY = re.compile(r"unitree/v1/captures/(\d{4}-\d{2}-\d{2})\.json\.gz")
LAKE_KEY = re.compile(r"unitree/v1/lake/snapshot_date=(\d{4}-\d{2}-\d{2})/(capacity\.parquet|capture\.json)")


def key_date(key):
    match = CAPTURE_KEY.fullmatch(key) or LAKE_KEY.fullmatch(key) or HISTORICAL_KEY.fullmatch(key)
    require(match is not None, "Unexpected object in dedicated UniTree bucket")
    date = match.group(1)
    require(dt.date.fromisoformat(date).isoformat() == date, "Invalid object date")
    return date


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(cap):
    return gzip.compress(json.dumps({"version": 1, "metadata":cap.metadata, "rows":cap.rows},
                         ensure_ascii=False,separators=(",",":"),allow_nan=False).encode(),mtime=0)


def decode(data):
    require(len(data)<=MAX_ITEM, "Capture exceeds compressed size limit")
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as f:
        raw=f.read(MAX_UNCOMPRESSED+1)
    require(len(raw)<=MAX_UNCOMPRESSED,"Capture exceeds decompressed limit")
    item=json.loads(raw)
    require(item["version"]==1,"Unsupported cloud capture version")
    meta=item["metadata"]
    cap=Capture(meta[0],meta[1],meta[2],*(tuple(map(tuple, rows)) for rows in item["rows"]))
    validate_capture(cap)
    require(tuple(meta)==cap.metadata,"Cloud capture checksum/count mismatch")
    return cap


def inventory_check(items):
    require(len(items)<=MAX_OBJECTS,"R2 object-count guard exceeded")
    require(sum(items.values())<=MAX_BYTES,"R2 1 GB storage guard exceeded")
    for key,size in items.items():
        key_date(key)
        require(0<size<=MAX_ITEM,"R2 object size guard exceeded")


class R2:
    def __init__(self):
        require(os.environ.get("UNITREE_R2_APPROVED")=="true",
                "R2 disabled: confirm account-wide free-tier headroom before enabling")
        import boto3
        from botocore.config import Config
        account=os.environ["R2_ACCOUNT_ID"]
        require(bool(re.fullmatch(r"[0-9a-fA-F]{32}",account)),"Invalid R2 account ID")
        self.bucket=os.environ["R2_BUCKET"]
        require(self.bucket=="unitree-analytics","Use the dedicated private unitree-analytics bucket")
        self.client=boto3.client("s3",endpoint_url=f"https://{account}.r2.cloudflarestorage.com",
            region_name="auto",aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
            aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
            config=Config(connect_timeout=10,read_timeout=30,retries={"total_max_attempts":3,"mode":"standard"},
                          request_checksum_calculation="when_required",response_checksum_validation="when_required"))
        self.items={}
        # Inspect entire dedicated bucket, not merely the project's prefix.
        for page in self.client.get_paginator("list_objects_v2").paginate(Bucket=self.bucket,PaginationConfig={"PageSize":500}):
            for obj in page.get("Contents",[]):
                self.items[obj["Key"]]=obj["Size"]
            inventory_check(self.items)

    def get(self,key):
        require(key in self.items,"Missing cloud object")
        size=self.items[key]
        result=self.client.get_object(Bucket=self.bucket,Key=key)
        with closing(result["Body"]) as body:
            data=body.read(MAX_ITEM+1)
        require(len(data)==size and len(data)<=MAX_ITEM,"Cloud object size changed during read")
        return data

    def put(self,key,data):
        key_date(key)
        require(key not in self.items,"Immutable cloud object already exists")
        # Enforce limits BEFORE any write. Workflow serializes writers; conditional write disallows overwrite.
        inventory_check({**self.items,key:len(data)})
        self.client.put_object(Bucket=self.bucket,Key=key,Body=data,IfNoneMatch="*",
                               ContentType="application/octet-stream")
        self.items[key]=len(data)


def capture_key(date):
    return PREFIX+"captures/"+date+".json.gz"


def lake_key(date,filename):
    return PREFIX+"lake/snapshot_date="+date+"/"+filename


def restore(store,archive):
    count=0
    inventory_check(store.items)
    with closing(sqlite_open(archive)) as con:
        for key in sorted(k for k in store.items if CAPTURE_KEY.fullmatch(k)):
            cap=decode(store.get(key))
            require(cap.date==key_date(key),"Cloud capture date/key mismatch")
            ingest_capture(con,cap)
            count+=1
    return count


def publish(store,archive,lake):
    export_archive(archive,lake)
    result={"inserted_captures":0,"unchanged_captures":0,"uploaded_objects":0}
    with closing(sqlite_open(archive)) as con:
        local_dates={r[0] for r in con.execute("SELECT snapshot_date FROM dim_capture")}
        remote_dates={key_date(k) for k in store.items if CAPTURE_KEY.fullmatch(k)}
        require(remote_dates<=local_dates,"Restore remote captures before publishing; refusing to omit dates")
        # Preflight all missing objects before the first mutation; reserve metadata headroom.
        planned=dict(store.items)
        for date in sorted(local_dates):
            cap=audit_date(con,date)
            for key,size in ((capture_key(date),len(encode(cap))),
                             (lake_key(date,"capacity.parquet"),(lake/f"snapshot_date={date}"/"capacity.parquet").stat().st_size),
                             (lake_key(date,"capture.json"),1024)):
                planned.setdefault(key,size)
        inventory_check(planned)
        for date in sorted(local_dates):
            cap=audit_date(con,date)
            ckey=capture_key(date)
            if ckey in store.items:
                existing=decode(store.get(ckey))
                require(existing.date==date and existing.digest==cap.digest,"Conflicting immutable cloud capture")
                result["unchanged_captures"]+=1
            else:
                store.put(ckey,encode(cap))
                result["inserted_captures"]+=1
                result["uploaded_objects"]+=1
            pkey=lake_key(date,"capacity.parquet")
            mkey=lake_key(date,"capture.json")
            if pkey in store.items:
                data=store.get(pkey)
            else:
                data=(lake/f"snapshot_date={date}"/"capacity.parquet").read_bytes()
                store.put(pkey,data)
                result["uploaded_objects"]+=1
            require(pq.ParquetFile(pa.BufferReader(data)).read().equals(capture_table(cap)),
                    f"Remote Parquet values do not match capture: {date}")
            meta={"format_version":1,"snapshot_date":date,"rows":len(cap.offerings),
                  "source_payload_sha256":cap.digest,"parquet_sha256":digest(data)}
            if mkey in store.items:
                require(json.loads(store.get(mkey))==meta,"Conflicting remote Parquet metadata")
            else:
                store.put(mkey,json.dumps(meta,sort_keys=True,separators=(",",":")).encode())
                result["uploaded_objects"]+=1
    return dict(**result,object_count=len(store.items),stored_bytes=sum(store.items.values()),
                storage_cap_bytes=MAX_BYTES)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("operation",choices=["restore","publish"])
    p.add_argument("--output",type=Path,default=HERE/"output")
    p.add_argument("--prompt",action="store_true",help="Prompt privately for R2 credentials; do not save them")
    a=p.parse_args()
    if a.prompt:
        from getpass import getpass
        os.environ["R2_BUCKET"]="unitree-analytics"
        for name in ("R2_ACCOUNT_ID","R2_ACCESS_KEY_ID","R2_SECRET_ACCESS_KEY"):
            os.environ[name]=getpass(name+": ").strip()
    store=R2()
    if a.operation=="restore":
        print(json.dumps({"restored_captures":restore(store,a.output/"history.sqlite")},indent=2))
    else:
        archive=a.output/"history.sqlite"
        require(archive.is_file(),"Local archive missing; collect and audit before seeding")
        restore(store,archive)
        print(json.dumps(publish(store,archive,a.output/"lake"),indent=2))


if __name__=="__main__":
    main()
