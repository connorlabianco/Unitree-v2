from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from analytics.cloud_store import inventory_check
from analytics.historical_quarters import (
    decode, encode, page_path, prepare, public_summary, quarter_range,
)
from analytics.history import ingest_capture, sqlite_open
from analytics.public_dashboard import render
from test_history import synthetic_capture


def course(q, cid, enrolled, seats):
    return dict(quarter=q, courseId=cid, classSections=[
        dict(section="0100", enrolledTotal=enrolled, maxEnroll=seats),
        dict(section="0101", enrolledTotal=99, maxEnroll=99),
        dict(section="0200", courseCancelled="Y", enrolledTotal=99, maxEnroll=99)])


class HistoricalQuartersTests(unittest.TestCase):
    def fixture(self, root):
        date = "2026-12-30"
        quarters = quarter_range(date)
        self.assertEqual((quarters[0], quarters[-1], len(quarters)), ("20234", "20264", 13))
        cache = root/"cache"
        for i,q in enumerate(quarters):
            path = page_path(cache,q,1,quarters[-1])
            if q == "20234":
                self.assertEqual(path.name,"bc5c70471e4dc88d3a04.json")
            if q == "20264":
                self.assertEqual(path.name,"af3300394730db1569a1.json")
            path.parent.mkdir(parents=True,exist_ok=True)
            rows = [course(q,"CMPSC 101",10 if i<10 else 8,10),
                    course(q,"CMPSC 201",10,10),course(q,"MATH 1",1,2)]
            path.write_text(json.dumps(dict(total=3,classes=rows)))
        folder = root/"build"
        folder.mkdir()
        db = folder/"warehouse.sqlite"
        with closing(sqlite3.connect(db)) as con:
            con.execute("CREATE TABLE fact_fill_history(course_id,full_quarters,observed_quarters,median_fill_rate)")
            con.execute("INSERT INTO fact_fill_history VALUES ('CMPSC 101',10,13,1.0)")
            con.commit()
        manifest = dict(as_of=date,build_id="a"*24,validation={"schedule_report_reconciled":True},
                        artifacts={"warehouse.sqlite":hashlib.sha256(db.read_bytes()).hexdigest()})
        (folder/"build.json").write_text(json.dumps(manifest))
        return cache,folder,quarters

    def test_offline_import_reconciles_and_is_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            cache,folder,quarters=self.fixture(root)
            payload=prepare(cache,folder)
            self.assertEqual(len(payload["rows"]),39)
            self.assertEqual(decode(encode(payload)),payload)
            data=public_summary(payload)
            self.assertEqual(data["quarters"],quarters)
            self.assertEqual(sum(x["observed"] for x in data["observations"]),13)
            self.assertEqual(sum(x["full"] for x in data["observations"]),10)
            self.assertEqual(data["subjects"],[{"subject":"CMPSC","courses":1,"usually_full":1}])
            self.assertNotIn("CMPSC 101",json.dumps(data))
            inventory_check({"unitree/v1/historical/2026-12-30.json.gz":len(encode(payload))})
            archive=root/"history.sqlite"
            with closing(sqlite_open(archive)) as con:
                ingest_capture(con,synthetic_capture("2026-12-17",{"CMPSC 101":(8,10)}))
            result=render(archive,root/"public",historical=data)
            exported=json.loads((result/"data.json").read_bytes())
            self.assertEqual(exported["historical"],data)
            self.assertEqual(exported["dates"],["2026-12-17"])
            self.assertNotIn("CMPSC 101",json.dumps(exported))

    def test_missing_or_different_cache_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache,folder,quarters=self.fixture(Path(tmp))
            path=page_path(cache,quarters[0],1,quarters[-1])
            content=json.loads(path.read_bytes())
            content["classes"][0]["classSections"][0]["enrolledTotal"]=0
            path.write_text(json.dumps(content))
            with self.assertRaisesRegex(ValueError,"differs from validated build"):
                prepare(cache,folder)
            path.unlink()
            with self.assertRaisesRegex(ValueError,"Missing cached page"):
                prepare(cache,folder)


if __name__ == "__main__":
    unittest.main()
