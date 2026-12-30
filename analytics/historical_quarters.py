"""Offline import of previously cached historical quarter course capacity.

Only numerical course-quarter data is retained, never raw API responses,
student/section/instructor identifiers, locations or credentials.
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import io
import json
import os
import sqlite3
import statistics
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from analytics.refresh import HERE, ROOT, require, verify_build
from unitree.ids import index_to_code, normalize_padded, quarter_index, split_id
from unitree.schedule_records import lectures, undergraduate

API = "https://api.ucsb.edu/academics/curriculums/v3/classes/search"
PAGE_SIZE = 100
MAX_PAGES = 80
MAX_BYTES = 4 * 1024 * 1024
MAX_RAW = 32 * 1024 * 1024


def quarter_range(date):
    day = dt.date.fromisoformat(date)
    current = quarter_index(f"{day.year}{(day.month-1)//3+1}")
    return [index_to_code(i) for i in range(current-12, current+1)]


def page_path(root, quarter, page, current):
    params = dict(quarter=quarter, pageNumber=page, pageSize=PAGE_SIZE, includeClassSections="true")
    key = hashlib.sha256(json.dumps([API, params, None], sort_keys=True).encode()).hexdigest()[:20]
    return root / ("now" if quarter == current else "") / (key + ".json")


def cached_quarter(root, quarter, current):
    classes = []
    total = None
    for page in range(1, MAX_PAGES+1):
        path = page_path(root, quarter, page, current)
        require(path.is_file(), f"Missing cached page: quarter {quarter}, page {page}. No API call made.")
        item = json.loads(path.read_text())
        count = item.get("total")
        require(type(count) is int and count > 0 and (total is None or total == count),
                f"Inconsistent cached page total: {quarter}")
        total = count
        batch = item.get("classes")
        require(isinstance(batch, list) and len(batch) <= PAGE_SIZE, f"Invalid cached page: {quarter}")
        require(batch or page*PAGE_SIZE >= total, f"Empty non-final page: {quarter}")
        classes.extend(batch)
        if page*PAGE_SIZE >= total:
            break
    else:
        raise ValueError(f"Quarter {quarter} exceeds offline page budget")
    ids = [normalize_padded(c.get("courseId") or "") for c in classes]
    require(all(ids) and len(set(ids)) == len(ids), f"Duplicate/missing course ID: {quarter}")
    require(all(c.get("quarter") is None or str(c["quarter"]) == quarter for c in classes),
            f"Mixed cached quarter: {quarter}")
    short = total-len(classes)
    require(0 <= short <= max(3, 0.002*total), f"Cached course total does not reconcile: {quarter}")
    result = []
    for cid, course in zip(ids, classes, strict=True):
        ls = lectures(course)
        if not ls:
            continue
        require(all(type(x[k]) is int and x[k] >= (-2 if k == 'enrolled' else 0) for x in ls for k in ("seats", "enrolled")),
                f"Invalid historical enrollment: {quarter}")
        result.append([quarter, cid, len(ls), sum(x["enrolled"] for x in ls), sum(x["seats"] for x in ls)])
    require(result, f"No primary lectures in {quarter}")
    return result, [quarter, total, len(classes), short]


def history_by_course(rows):
    rates = defaultdict(list)
    for _, cid, _, enrolled, seats in rows:
        if undergraduate(cid) and seats >= 10:
            rates[cid].append(enrolled/seats)
    return {cid: [sum(r >= 0.95 for r in rs), len(rs), round(min(1.2, statistics.median(rs)), 2)]
            for cid, rs in rates.items()}


def validate(payload):
    require(set(payload) == {"version", "as_of", "build_id", "coverage", "rows", "summary_sha256"}, "Invalid historical schema")
    require(payload["version"] == 1, "Invalid historical version")
    quarters = quarter_range(payload["as_of"])
    require(len(payload["build_id"]) == 24 and all(c in "0123456789abcdef" for c in payload["build_id"]),
            "Invalid historical build ID")
    require([x[0] for x in payload["coverage"]] == quarters, "Historical quarter coverage incomplete")
    require(all(len(x) == 4 and all(type(n) is int and n >= 0 for n in x[1:])
                and x[1]-x[2] == x[3] and x[3] <= max(3, .002*x[1]) and x[2] > 0
                for x in payload["coverage"]), "Invalid historical source coverage")
    rows = payload["rows"]
    keys = []
    for q, cid, n, enrolled, seats in rows:
        require(q in quarters and cid == normalize_padded(cid) and bool(split_id(cid)[0]), "Invalid historical key")
        require(all(type(x) is int for x in (n, enrolled, seats)) and n > 0 and seats >= 0 and enrolled >= -2*n, "Invalid historical fact")
        keys.append((q,cid))
    require(keys == sorted(set(keys)) and {q for q,_ in keys} == set(quarters), "Historical row keys invalid")
    counts = defaultdict(int)
    for q,_ in keys:
        counts[q] += 1
    require(all(counts[q] <= returned for q,_,returned,_ in payload["coverage"]), "Historical row count exceeds source")
    require(summary_digest(history_by_course(rows)) == payload["summary_sha256"], "Historical summary checksum mismatch")
    return payload


def summary_digest(summary):
    return hashlib.sha256(json.dumps(summary, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def prepare(cache, folder):
    manifest = verify_build(folder)
    require(manifest["validation"]["schedule_report_reconciled"], "Use a reconciled live build")
    date = manifest["as_of"]
    quarters = quarter_range(date)
    rows, coverage = [], []
    for q in quarters:
        facts, count = cached_quarter(cache, q, quarters[-1])
        rows.extend(facts)
        coverage.append(count)
    rows.sort(key=lambda x: (x[0], x[1]))
    with closing(sqlite3.connect((folder/"warehouse.sqlite").resolve().as_uri()+"?mode=ro", uri=True)) as con:
        expected = {cid: [full, count, median] for cid,full,count,median in con.execute(
            "SELECT course_id,full_quarters,observed_quarters,median_fill_rate FROM fact_fill_history")}
    actual = history_by_course(rows)
    require(actual == expected, "Cached history differs from validated build; preserve the cache and inspect before upload")
    return validate(dict(version=1, as_of=date, build_id=manifest["build_id"], coverage=coverage,
                         rows=rows, summary_sha256=summary_digest(expected)))


def encode(payload):
    validate(payload)
    raw = json.dumps(payload, separators=(",", ":"), allow_nan=False).encode()
    require(len(raw) <= MAX_RAW, "Historical payload too large")
    data = gzip.compress(raw, mtime=0)
    require(len(data) <= MAX_BYTES, "Compressed history exceeds object cap")
    return data


def decode(data):
    require(len(data) <= MAX_BYTES, "Compressed history too large")
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as f:
        raw = f.read(MAX_RAW+1)
    require(len(raw) <= MAX_RAW, "Historical payload too large")
    return validate(json.loads(raw))


def public_summary(payload):
    validate(payload)
    by_term = defaultdict(lambda: [0,0,0,0])
    for q,cid,_,enrolled,seats in payload["rows"]:
        if undergraduate(cid) and seats >= 10:
            subject = split_id(cid)[0]
            r = by_term[q,subject]
            r[0] += 1
            r[1] += int(enrolled/seats >= .95)
            r[2] += enrolled
            r[3] += seats
    by_subject = defaultdict(lambda: [0,0])
    for cid,(full,observed,_) in history_by_course(payload["rows"]).items():
        r = by_subject[split_id(cid)[0]]
        r[0] += 1
        r[1] += int(observed >= 2 and full*3 >= observed*2)
    return dict(as_of=payload["as_of"], quarters=quarter_range(payload["as_of"]),
                observations=[dict(quarter=q,subject=s,observed=v[0],full=v[1],enrolled=v[2],seats=v[3])
                              for (q,s),v in sorted(by_term.items())],
                subjects=[dict(subject=s,courses=v[0],usually_full=v[1]) for s,v in sorted(by_subject.items())])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("operation", choices=["prepare", "publish"])
    p.add_argument("--cache", type=Path, default=ROOT/"data/raw/ucsb_api")
    p.add_argument("--build-root", type=Path, default=HERE/"output/builds_live")
    p.add_argument("--file", type=Path, default=HERE/"output/historical_quarters.json.gz")
    a = p.parse_args()
    if a.operation == "prepare":
        pointer = json.loads((a.build_root/"latest.json").read_bytes())
        payload = prepare(a.cache, a.build_root/"builds"/pointer["build_id"])
        data = encode(payload)
        a.file.parent.mkdir(parents=True, exist_ok=True)
        a.file.write_bytes(data)
    else:
        from getpass import getpass
        from analytics.cloud_store import R2, HISTORICAL_KEY, capture_key, decode as decode_capture, inventory_check
        require(os.environ.get("UNITREE_HISTORICAL_APPROVED")=="true",
                "Confirm authorization for private derived historical storage and data residency first")
        data = a.file.read_bytes()
        payload = decode(data)
        key = "unitree/v1/historical/"+payload["as_of"]+".json.gz"
        require(HISTORICAL_KEY.fullmatch(key) is not None, "Invalid historical object key")
        os.environ["R2_BUCKET"] = "unitree-analytics"
        for name in ("R2_ACCOUNT_ID","R2_ACCESS_KEY_ID","R2_SECRET_ACCESS_KEY"):
            os.environ[name] = getpass(name+": ").strip()
        store = R2()
        ckey = capture_key(payload["as_of"])
        require(ckey in store.items, "Upload the matching daily capture before historical import")
        require(decode_capture(store.get(ckey)).build_id == payload["build_id"],
                "Historical source does not match the archived daily capture")
        if key in store.items:
            require(decode(store.get(key)) == payload, "Conflicting historical archive; not overwritten")
        else:
            inventory_check({**store.items,key:len(data)})
            store.put(key,data)
        require(decode(store.get(key)) == payload, "Uploaded historical archive failed readback")
        print(json.dumps({"object_count":len(store.items),"stored_bytes":sum(store.items.values())}))
    summary = history_by_course(payload["rows"])
    print(json.dumps({"source_as_of":payload["as_of"],"quarters":len(payload["coverage"]),
                      "private_course_quarter_rows":len(payload["rows"]),"eligible_courses":len(summary),
                      "eligible_observations":sum(v[1] for v in summary.values()),
                      "usually_full_courses":sum(v[1]>=2 and v[0]*3>=v[1]*2 for v in summary.values()),
                      "compressed_bytes":len(data),"raw_api_calls":0}, indent=2))


if __name__ == "__main__":
    main()
