"""Export audited snapshots as immutable, Hive-date-partitioned Parquet."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

import pyarrow as pa
import pyarrow.dataset as ds
import pyarrow.parquet as pq

from analytics.history import DEFAULT_DB, audit_date
from analytics.refresh import HERE, digest_file, require, write_json

DEFAULT_LAKE = HERE / "output/lake"
FILE = "capacity.parquet"
METADATA = "capture.json"
STRINGS = ("course_id", "quarter_code", "subject_code", "level_band", "quarter_label")
NUMBERS = ("lecture_count", "enrolled_total", "reported_seats", "enrolled_with_capacity",
           "zero_capacity_lectures", "over_capacity_lectures", "closed_lectures",
           "full_or_closed_lectures", "open_reported_seats", "all_full_or_closed")
SCHEMA = pa.schema([*(pa.field(c, pa.string(), nullable=False) for c in STRINGS),
                    *(pa.field(c, pa.int64(), nullable=False) for c in NUMBERS)])
PARTITION = ds.partitioning(pa.schema([("snapshot_date", pa.string())]), flavor="hive")


def capture_table(cap):
    courses = {r[1]: (r[2], r[4]) for r in cap.courses}
    terms = {r[1]: r[4] for r in cap.terms}
    rows = [(r[1], r[2], *courses[r[1]], terms[r[2]], *r[3:]) for r in cap.offerings]
    return pa.Table.from_arrays([pa.array(col, type=f.type) for f, col in zip(SCHEMA, zip(*rows), strict=True)], schema=SCHEMA)


def partition_date(path):
    require(path.name.startswith("snapshot_date="), "Invalid partition directory")
    date = path.name.split("=", 1)[1]
    require(dt.date.fromisoformat(date).isoformat() == date, "Invalid partition date")
    return date


def verify_partition(folder, *, table=None, source_digest=None):
    date = partition_date(folder)
    meta = json.loads((folder / METADATA).read_text())
    require(meta["format_version"] == 1 and meta["snapshot_date"] == date, "Invalid partition metadata")
    require({p.name for p in folder.iterdir()} == {FILE, METADATA}, f"Unexpected partition files: {date}")
    require(digest_file(folder / FILE) == meta["parquet_sha256"], f"Parquet checksum mismatch: {date}")
    pf = pq.ParquetFile(folder / FILE)
    require(pf.schema_arrow.equals(SCHEMA) and pf.metadata.num_rows == meta["rows"], f"Parquet schema/count mismatch: {date}")
    if source_digest is not None:
        require(meta["source_payload_sha256"] == source_digest, f"Conflicting partition source: {date}")
    if table is not None:
        require(pf.read().equals(table), f"Parquet values differ from source: {date}")
    return meta


def write_partition(root, date, table, source_digest):
    root.mkdir(parents=True, exist_ok=True)
    dest = root / f"snapshot_date={date}"
    partition_date(dest)
    if dest.exists():
        verify_partition(dest, table=table, source_digest=source_digest)
        return "unchanged"
    # Stage outside the dataset, on the same filesystem, before atomic publication.
    with tempfile.TemporaryDirectory(prefix=".lake-stage-", dir=root.parent) as temp:
        stage = Path(temp) / dest.name
        stage.mkdir()
        pq.write_table(table, stage / FILE, compression="zstd", row_group_size=65536)
        write_json(stage / METADATA, dict(format_version=1, snapshot_date=date, rows=table.num_rows,
                   source_payload_sha256=source_digest, parquet_sha256=digest_file(stage / FILE)))
        verify_partition(stage, table=table, source_digest=source_digest)
        try:
            stage.rename(dest)
        except OSError:
            if not dest.exists():
                raise
            verify_partition(dest, table=table, source_digest=source_digest)
            return "unchanged"
    return "inserted"


def lake_files(root):
    folders = sorted(root.iterdir())
    require(folders, "Lake has no published partitions")
    for folder in folders:
        require(folder.is_dir(), "Unexpected file in lake root")
        verify_partition(folder)
    return [f / FILE for f in folders]


def dataset(root):
    return ds.dataset(lake_files(root), format="parquet", partitioning=PARTITION,
                      partition_base_dir=str(root))


def export_archive(archive=DEFAULT_DB, root=DEFAULT_LAKE):
    require(archive.is_file(), "Capture archive missing")
    require(root.resolve() != archive.resolve().parent, "Use a dedicated lake directory")
    require("builds" not in root.resolve().parts, "Lake must not modify phase-one builds")
    with closing(sqlite3.connect(archive.resolve().as_uri()+"?mode=ro", uri=True)) as con:
        con.execute("BEGIN")
        require(con.execute("PRAGMA integrity_check").fetchone()[0]=="ok", "Archive integrity failed")
        require(not list(con.execute("PRAGMA foreign_key_check")), "Archive contains orphan keys")
        dates = [r[0] for r in con.execute("SELECT snapshot_date FROM dim_capture ORDER BY snapshot_date")]
        require(dates, "No audited captures")
        if root.exists() and any(root.iterdir()):
            existing = lake_files(root)
            require({partition_date(p.parent) for p in existing} <= set(dates),
                    "Lake contains dates outside the source archive")
        counts = {"inserted": 0, "unchanged": 0}
        # Every commit independently reconciles all values with the archive.
        for date in dates:
            cap = audit_date(con, date)
            status = write_partition(root, date, capture_table(cap), cap.digest)
            counts[status] += 1
    files = lake_files(root)
    require({partition_date(p.parent) for p in files} == set(dates), "Lake contains dates outside the source archive")
    return dict(**counts, partitions=len(files), rows=sum(pq.ParquetFile(p).metadata.num_rows for p in files))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--archive", type=Path, default=DEFAULT_DB)
    p.add_argument("--lake", type=Path, default=DEFAULT_LAKE)
    a=p.parse_args()
    print(json.dumps(export_archive(a.archive, a.lake), indent=2))


if __name__ == "__main__":
    main()
