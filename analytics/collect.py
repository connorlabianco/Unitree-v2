"""A local, one-shot collection job for Task Scheduler. No network unless --fetch."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

from analytics.history import audit_date, history_summary, ingest_capture, read_capture, sqlite_open
from analytics.lake import export_archive
from analytics.refresh import ROOT, HERE, build, require, write_json


@contextmanager
def exclusive_job(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise RuntimeError("Collector already running or stale lock; verify no collector is active before removing lock") from None
    try:
        with os.fdopen(fd, "w") as f:
            f.write(str(os.getpid()))
        yield
    finally:
        path.unlink(missing_ok=True)


def fetch_capture(output, today):
    from unitree import config
    require(bool(config.UCSB_API_KEY), "UCSB_API_KEY not configured; live collection disabled")
    # Only private, temporary exports are changed; the deployed site is untouched.
    with tempfile.TemporaryDirectory(prefix="capture-", dir=output) as folder:
        stage = Path(folder)
        source = stage / "source"
        source.mkdir()
        shutil.copy2(ROOT/"site/data/manifest.json", source/"manifest.json")
        shutil.copytree(ROOT/"site/data/courses", source/"courses")
        report = stage/"schedule_report.json"
        subprocess.run([sys.executable, str(ROOT/"scripts/update_schedule.py"),
                        "--schedule-output", str(source/"schedule.json"),
                        "--report-output", str(report)], cwd=ROOT, check=True)
        require(json.loads((source/"schedule.json").read_text())["as_of"] == today,
                "Live fetch did not produce today's source date")
        return read_capture(build(source, report, output/"builds_live"))


def collect(output, *, fetch=False, postgres_port=None):
    output = output.resolve()
    require("builds" not in output.parts, "Collector must not write inside immutable builds")
    output.mkdir(parents=True, exist_ok=True)
    archive = output/"history.sqlite"
    started = dt.datetime.now(dt.timezone.utc)
    job_id = started.strftime("%Y%m%dT%H%M%SZ")+"-"+uuid.uuid4().hex[:8]
    report = {"job_id":job_id, "started_utc":started.isoformat(), "mode":"live" if fetch else "local"}
    with exclusive_job(output/"collect.lock"):
        try:
            with closing(sqlite_open(archive)) as con:
                today = dt.date.today().isoformat()
                if fetch and con.execute("SELECT 1 FROM dim_capture WHERE snapshot_date = ?", (today,)).fetchone():
                    cap = audit_date(con, today)
                    report["capture_status"] = "unchanged"
                    report["network"] = "skipped_existing_today"
                else:
                    cap = fetch_capture(output,today) if fetch else read_capture(build(
                        ROOT/"site/data", ROOT/"reports/schedule.json", output))
                    report["capture_status"] = ingest_capture(con, cap)
                    report["network"] = "live_fetch" if fetch else "none"
                report.update(snapshot_date=cap.date, history=history_summary(con))
            report["lake"] = export_archive(archive, output/"lake")
            if postgres_port is not None:
                from analytics.history_postgres import sync_history
                added, skipped = sync_history(archive, host="127.0.0.1", port=postgres_port, user="postgres")
                report["postgres"] = {"inserted":added,"unchanged":skipped}
            report["status"] = "success"
        except Exception as exc:
            report["status"] = "failed"
            # No raw API response, credentials or subprocess command in durable run records.
            report["error_type"] = type(exc).__name__
            raise
        finally:
            report["finished_utc"] = dt.datetime.now(dt.timezone.utc).isoformat()
            logs = output/"runs"
            logs.mkdir(exist_ok=True)
            write_json(logs/(job_id+".json"), report)
            print(json.dumps(report, indent=2))
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--fetch", action="store_true", help="Explicitly authorize live UCSB API fetch, max one successful date per day")
    p.add_argument("--output", type=Path, default=HERE/"output")
    p.add_argument("--postgres-port", type=int, help="Optional sync to a running local PostgreSQL database")
    a=p.parse_args()
    collect(a.output, fetch=a.fetch, postgres_port=a.postgres_port)


if __name__ == "__main__":
    main()
