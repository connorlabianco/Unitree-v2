"""Build a static, privacy-minimized observed capacity dashboard for Pages.

No credentials, course-level lecture records, raw responses, or local paths.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from analytics.history import DEFAULT_DB, audit_date
from analytics.refresh import HERE, require


def render(archive, output, *, historical=None):
    require(archive.is_file(),"Archive missing")
    with closing(sqlite3.connect(archive.resolve().as_uri()+"?mode=ro",uri=True)) as con:
        con.row_factory=sqlite3.Row
        dates=[r[0] for r in con.execute("SELECT snapshot_date FROM dim_capture ORDER BY snapshot_date")]
        require(dates,"No published observations")
        for day in dates:
            audit_date(con,day)
        # Limit the public surface, not the canonical R2 history.
        dates=dates[-180:]
        # Only aggregate fields at subject/term/date grain, no course titles or identifiers.
        rows=[dict(r) for r in con.execute("""SELECT snapshot_date,quarter_code,subject_code,
            SUM(course_offerings) AS offerings,SUM(enrollments) AS enrolled,
            SUM(reported_seats) AS seats,SUM(comparable_enrollments) AS comparable,
            SUM(fully_blocked_offerings) AS blocked,SUM(open_reported_seats) AS open_seats
            FROM v_daily_subject_capacity WHERE snapshot_date >= ? GROUP BY snapshot_date,quarter_code,subject_code
            ORDER BY snapshot_date,quarter_code,subject_code""",(dates[0],))]
    output.mkdir(parents=True,exist_ok=True)
    payload=json.dumps(dict(schema_version=1,dates=dates,observations=rows,historical=historical),separators=(",",":"),allow_nan=False).encode()
    require(len(payload)<=8*1024*1024,"Public dashboard data exceeds 8 MiB limit")
    (output/"data.json").write_bytes(payload)
    shutil.copy2(HERE/"public"/"index.html",output/"index.html")
    return output


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--archive",type=Path,default=DEFAULT_DB)
    p.add_argument("--output",type=Path,default=HERE/"output/public")
    a=p.parse_args()
    print(render(a.archive,a.output))


if __name__=="__main__":
    main()
