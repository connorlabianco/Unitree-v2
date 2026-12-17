"""catalog.ucsb.edu: course titles/descriptions/prerequisite text via the Coursedog JSON API
that the catalog page itself calls (no Selenium needed)."""
from __future__ import annotations

import html as _html
import os
import re

import pandas as pd

from .. import config as C
from ..ids import level_band, make_id
from ..logutil import log, record, stage
from .http import cached_json

URL = f"{C.COURSEDOG_BASE}/cm/ucsb/courses/search/%24filters"
PAGE = 1000
HDR = {"Origin": "https://catalog.ucsb.edu", "Referer": "https://catalog.ucsb.edu/",
       "Content-Type": "application/json"}
BODY = {"condition": "AND", "filters": [{"id": "x", "condition": "and", "filters": [
    {"id": "status-course", "condition": "field", "name": "status", "inputType": "select",
     "group": "course", "type": "is", "value": "Active"}]}]}


LATEST = "2099-12-31"


def as_of() -> str:
    """Date whose catalog version we want (env CATALOG_AS_OF=YYYY-MM-DD). Default: the latest approved version of each
    course, which is what catalog.ucsb.edu displays (versions effective at the start of next quarter are already live).
    Coursedog's effectiveDatesRange is a point-in-time selector: a wide range returns an arbitrary older version
    (e.g. CMPSC 130A came back with its 2021 prerequisites), a single day returns the version in force that day."""
    return os.environ.get("CATALOG_AS_OF") or LATEST


def clean_requisite(v: str) -> str:
    v = re.sub(r"</(p|tr|li)>|<br\s*/?>", " ", v or "", flags=re.I)
    v = _html.unescape(re.sub(r"<[^>]+>", "", v))
    v = re.sub(r"^\s*pre-?requisites?\s*:\s*", "", v.replace("\xa0", " "), flags=re.I)
    return re.sub(r"\s+", " ", v).strip()


def fetch_raw(effective: str | None = None) -> list[dict]:
    effective = effective or f"{as_of()},{as_of()}"
    out, skip = [], 0
    while True:
        params = dict(catalogId=C.COURSEDOG_CATALOG_ID, skip=skip, limit=PAGE,
                      orderBy="_id",  # unique sort key: non-unique keys overlap pages and silently drop rows
                       formatDependents="false",
                      effectiveDatesRange=effective,
                      columns="code,name,description,credits,requisites,subjectCode,courseNumber,"
                              "courseGroupId,departments,effectiveStartDate,alternativeCode")
        d = cached_json(C.RAW / "coursedog_courses", URL, method="POST", params=params,
                        body=BODY, headers=HDR)
        out += d["data"]
        skip += PAGE
        if skip >= d["listLength"]:
            n_unique = len({r["_id"] for r in out})
            assert n_unique == d["listLength"] == len(out), (
                f"pagination incomplete: {n_unique} unique of {d['listLength']}")
            return out


def _units(c: dict) -> tuple[float | None, float | None]:
    h = (c.get("credits") or {}).get("creditHours") or {}
    lo, hi = h.get("min"), h.get("max", h.get("min"))
    return lo, hi


def stage_catalog() -> tuple[pd.DataFrame, pd.DataFrame]:
    with stage("catalog_stage"):
        rows = fetch_raw()
        record("catalog_stage", raw_rows=len(rows), as_of=as_of())
        cs, subj = [], {}
        for c in rows:
            sc, num = (c.get("subjectCode") or "").strip(), (c.get("courseNumber") or "").strip()
            if not sc or not num:
                continue
            for dep in c.get("departments") or []:
                for code in dep.get("subjectCodes") or []:
                    subj.setdefault(code.strip().upper(), dep.get("displayName"))
            lo, hi = _units(c)
            cs.append(dict(
                course_id=make_id(sc, num), subject_code=sc.upper().strip(), number=num.upper(),
                level_band=level_band(num), title=c.get("name"), description=c.get("description"),
                units_min=lo, units_max=hi,
                prereq_text=clean_requisite(((c.get("requisites") or {}).get("requisitesFreeform") or {}).get("value", "")),
                effective_start=c.get("effectiveStartDate") or ""))
        df = pd.DataFrame(cs).sort_values("effective_start")
        n_dupe = int(df.duplicated("course_id").sum())
        df = df.drop_duplicates("course_id", keep="last").drop(columns="effective_start")
        sdf = pd.DataFrame(sorted(subj.items()), columns=["subject_code", "name"])
        df.to_parquet(C.STAGED / "catalog_courses.parquet")
        sdf.to_parquet(C.STAGED / "catalog_subjects.parquet")
        record("catalog_stage", courses=len(df), subjects=len(sdf), dropped_duplicate_versions=n_dupe)
        log.info("catalog: %d courses, %d subject-name rows", len(df), len(sdf))
        return df, sdf


if __name__ == "__main__":
    stage_catalog()
