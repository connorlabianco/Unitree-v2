"""Cloud-only daily capacity capture: future published terms, not twelve historical quarters."""
from __future__ import annotations

import datetime as dt
import json
import shutil
import tempfile
import uuid
from pathlib import Path
from zoneinfo import ZoneInfo

from analytics.history import read_capture
from analytics.refresh import ROOT, build, require, write_json

CAMPUS = ZoneInfo("America/Los_Angeles")


def campus_day():
    return dt.datetime.now(CAMPUS).date()


def future_terms(today):
    from unitree.ids import quarter_index, index_to_code
    current=quarter_index(f"{today.year}{(today.month-1)//3+1}")
    return [index_to_code(i) for i in range(current+1,current+4)]


def published_exports(quarters, base_schedule, base_report, today, shortfalls):
    # Imports the established schedule parser; independently computes report
    # undergraduate totals from raw primary lectures before SQL normalization.
    from unitree.schedule_records import lectures, facts, undergraduate
    from unitree.ids import normalize_padded
    require(bool(quarters),"No published future quarters returned")
    require(base_report["as_of"]==base_schedule["as_of"],"Historical baseline report date mismatch")
    filled=base_schedule["fill"]
    classes_now={}
    published={}
    report={**base_report,"as_of":today,"historical_fill_as_of":base_schedule["as_of"],
            "published":{},"all_classes":{},"full_on_download_day":{},
            "share_of_enrollment_in_full_classes":{},"api_shortfalls":shortfalls}
    for q,classes in sorted(quarters.items()):
        rows={}
        undergraduate_count=blocked_count=enrollment=blocked_enrollment=0
        for course in classes:
            cid=normalize_padded(course.get("courseId") or "")
            ls=lectures(course)
            if not ls:
                continue
            require(cid not in rows,"Duplicate course in API quarter")
            classes_now[cid]=facts(course)
            rows[cid]=[[x["times"],x["who"],x["enrolled"],x["seats"],int(x["closed"])] for x in ls]
            if undergraduate(cid):
                undergraduate_count+=1
                blocked=all(x["closed"] or (x["seats"]>0 and x["enrolled"]>=x["seats"]) for x in ls)
                en=sum(x["enrolled"] for x in ls)
                enrollment+=en
                blocked_count+=int(blocked)
                blocked_enrollment+=en if blocked else 0
        require(rows,"Published quarter has no primary offerings")
        require(undergraduate_count>0,"Published quarter has no undergraduate offerings")
        published[q]=rows
        report["published"][q]=undergraduate_count
        report["all_classes"][q]=len(rows)
        report["full_on_download_day"][q]=blocked_count
        report["share_of_enrollment_in_full_classes"][q]=blocked_enrollment/enrollment if enrollment else 0
    return {"as_of":today,"historical_fill_as_of":base_schedule["as_of"],"fill":filled,
            "published":published,"classes":classes_now},report


def fetch_published(output,previous_terms=()):
    import requests
    from unitree import config
    from unitree.etl.ucsb_api import fetch_quarter, SHORTFALL
    require(bool(config.UCSB_API_KEY),"UCSB API key missing")
    started=campus_day()
    candidates=future_terms(started)
    quarters={}
    cache_name="cloud-"+uuid.uuid4().hex
    cache=config.RAW/"ucsb_api"/cache_name
    try:
        for q in candidates:
            try:
                quarters[q]=fetch_quarter(q,folder=cache_name,max_pages=80)
            except requests.HTTPError as exc:
                if exc.response is not None and exc.response.status_code==400:
                    print(f"{q}: API reports unavailable")
                    continue
                raise
        require(set(previous_terms).intersection(candidates)<=quarters.keys(),
                "Previously available future term missing; refusing partial capture")
        require(campus_day()==started,"Capture crossed campus midnight; retry for one source date")
        today=started.isoformat()
        base_schedule=json.loads((ROOT/"site/data/schedule.json").read_text())
        base_report=json.loads((ROOT/"reports/schedule.json").read_text())
        schedule,report=published_exports(quarters,base_schedule,base_report,today,
                                           {q:SHORTFALL[q] for q in quarters})
        print(json.dumps({"published_terms": list(quarters), "source_shortfalls":report["api_shortfalls"],
                          "historical_fill_as_of":report["historical_fill_as_of"]}))
        with tempfile.TemporaryDirectory(prefix="cloud-capture-",dir=output) as folder:
            source=Path(folder)/"source"
            source.mkdir()
            shutil.copytree(ROOT/"site/data/courses",source/"courses")
            shutil.copy2(ROOT/"site/data/manifest.json",source/"manifest.json")
            write_json(source/"schedule.json",schedule)
            report_path=Path(folder)/"report.json"
            write_json(report_path,report)
            return read_capture(build(source,report_path,output/"cloud_build"))
    finally:
        # This disposable directory contains raw responses; never publish it.
        if cache.exists():
            shutil.rmtree(cache)
