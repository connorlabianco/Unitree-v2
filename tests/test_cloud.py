from __future__ import annotations

import datetime as dt
import json
import shutil
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from analytics.cloud_fetch import future_terms, published_exports
from analytics.cloud_store import (capture_key, decode, encode, inventory_check, lake_key,
                                   publish, restore, MAX_BYTES, MAX_ITEM)
from analytics.history import audit_date, ingest_capture, read_capture, sqlite_open
from analytics.public_dashboard import render
from analytics.refresh import ROOT, build, write_json
from test_history import synthetic_capture


class MemoryStore:
    def __init__(self):
        self.data={}
        self.items={}
    def get(self,key):
        return self.data[key]
    def put(self,key,data):
        if key in self.data:
            raise AssertionError("Attempted overwrite")
        inventory_check({**self.items,key:len(data)})
        self.data[key]=data
        self.items[key]=len(data)


class CloudTests(unittest.TestCase):
    def test_cloud_roundtrip_and_immutable_replay(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)
            src=path/"history.sqlite"
            cap=synthetic_capture("2026-12-17",{"CMPSC 101":(8,10)})
            with closing(sqlite_open(src)) as con:
                ingest_capture(con,cap)
            store=MemoryStore()
            self.assertEqual(decode(encode(cap)),cap)
            a=publish(store,src,path/"lake")
            self.assertEqual(a["uploaded_objects"],3)
            self.assertEqual(publish(store,src,path/"lake")["uploaded_objects"],0)
            dest=path/"restored"/"history.sqlite"
            self.assertEqual(restore(store,dest),1)
            with closing(sqlite_open(dest)) as con:
                self.assertEqual(audit_date(con,cap.date),cap)
                ingest_capture(con,synthetic_capture("2026-12-19",{"CMPSC 101":(10,10)}))
            self.assertEqual(publish(store,dest,path/"restored"/"lake")["inserted_captures"],1)
            with self.assertRaisesRegex(ValueError,"Restore remote"):
                publish(store,src,path/"lake")
            # Recover after an interrupted upload: remove derived objects in the fake store.
            k=lake_key(cap.date,"capacity.parquet")
            m=lake_key(cap.date,"capture.json")
            for key in (k,m):
                del store.data[key];del store.items[key]
            self.assertEqual(publish(store,dest,path/"restored"/"lake")["uploaded_objects"],2)
            out=render(dest,path/"public")
            payload=json.loads((out/"data.json").read_text())
            self.assertEqual(payload["dates"],["2026-12-17","2026-12-19"])
            self.assertEqual(payload["observations"][1]["enrolled"],10)
            self.assertNotIn("course_id",json.dumps(payload))
            self.assertNotIn("CMPSC 101",json.dumps(payload))

    def test_conflict_corruption_and_limits(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)
            cap=synthetic_capture("2026-12-17",{"CMPSC 101":(8,10)})
            store=MemoryStore()
            a=path/"history.sqlite"
            with closing(sqlite_open(a)) as con:
                ingest_capture(con,cap)
            publish(store,a,path/"lake")
            b=path/"other"/"history.sqlite"
            with closing(sqlite_open(b)) as con:
                ingest_capture(con,synthetic_capture(cap.date,{"CMPSC 101":(9,10)}))
            with self.assertRaisesRegex(ValueError,"Conflicting immutable cloud capture"):
                publish(store,b,path/"other"/"lake")
            with self.assertRaisesRegex(ValueError,"Unexpected object"):
                inventory_check({"other-project/file":1})
            entries={capture_key((dt.date(2020,1,1)+dt.timedelta(days=i)).isoformat()):MAX_ITEM for i in range(MAX_BYTES//MAX_ITEM+1)}
            with self.assertRaisesRegex(ValueError,"storage guard"):
                inventory_check(entries)
            with self.assertRaisesRegex(ValueError,"Capture exceeds"):
                decode(b"x"*(MAX_ITEM+1))
            store.data[lake_key(cap.date,"capture.json")]=b'{}'
            with self.assertRaisesRegex(ValueError,"Conflicting remote Parquet metadata"):
                publish(store,a,path/"lake")

    def test_daily_export_preserves_separate_fill_date(self):
        baseline=json.loads((ROOT/"site/data/schedule.json").read_text())
        report=json.loads((ROOT/"reports/schedule.json").read_text())
        lecture={"section":"0100","enrolledTotal":8,"maxEnroll":10,"classClosed":"N",
                 "timeLocations":[],"instructors":[]}
        raw={"courseId":"CMPSC 101","title":"Synthetic","classSections":[lecture]}
        schedule,rep=published_exports({"20271":[raw]},baseline,report,"2026-12-30",{"20271":0})
        self.assertEqual(schedule["as_of"],"2026-12-30")
        self.assertEqual(schedule["historical_fill_as_of"],baseline["as_of"])
        self.assertEqual(schedule["fill"],baseline["fill"])
        self.assertEqual(rep["published"]["20271"],1)
        self.assertEqual(rep["all_classes"]["20271"],1)
        self.assertEqual(rep["full_on_download_day"]["20271"],0)
        self.assertEqual(future_terms(dt.date(2026,12,30)),["20271","20272","20273"])
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)
            source=path/"source"
            source.mkdir()
            shutil.copy2(ROOT/"site/data/manifest.json",source/"manifest.json")
            shutil.copytree(ROOT/"site/data/courses",source/"courses")
            write_json(source/"schedule.json",schedule)
            write_json(path/"report.json",rep)
            cap=read_capture(build(source,path/"report.json",path/"output"))
            self.assertEqual(cap.date,"2026-12-30")
            self.assertEqual(len(cap.offerings),1)
            self.assertEqual(cap.offerings[0][4],8)


if __name__=="__main__":
    unittest.main()
