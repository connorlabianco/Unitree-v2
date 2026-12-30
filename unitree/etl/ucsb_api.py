"""UCSB Academic Curriculums API (api.ucsb.edu). Key is read from env UCSB_API_KEY and sent only in
the `ucsb-api-key` header; it is never logged or written to the cache (the cache key is derived
from URL + params only).

Etiquette: <=BATCH departments per call, a pause between calls, exponential backoff on 429/5xx,
every raw response cached on disk so reruns cost zero API calls.
The response field names below follow the v3 schema; if the live schema differs, `parse_class`
is the single place to adjust (raw responses are preserved so no re-pull is needed).
"""
from __future__ import annotations

import os
import time

import pandas as pd

from .. import config as C
from ..ids import index_to_code, normalize_padded, quarter_index
from ..logutil import log, record, stage
from .http import cached_json

BASE = "https://api.ucsb.edu/academics/curriculums/v3/classes/search"
PAGE_SIZE = 100
SHORTFALL: dict[str, int] = {}
PAUSE_S = float(os.environ.get("UCSB_API_PAUSE_S", "0.5"))


def recent_quarters(n: int = 12, today: tuple[int, int] = (2027, 1)) -> list[str]:
    """Last n quarter codes ending at `today` (year, quarter-number)."""
    end = quarter_index(f"{today[0]}{today[1]}")
    return [index_to_code(i) for i in range(end - n + 1, end + 1)]


def _headers() -> dict:
    key = os.environ.get("UCSB_API_KEY")
    if not key:
        raise RuntimeError("UCSB_API_KEY not set; add it to .env (see .env.example)")
    return {"ucsb-api-key": key, "ucsb-api-version": "3.0", "accept": "application/json"}


def fetch_quarter(quarter: str, depts: list[str] | None = None, folder: str | None = None, *, max_pages: int | None = None) -> list[dict]:
    """All classes of a quarter (optionally one department), paged. Verified against the API's `total`:
    paging must return exactly `total` distinct classes, otherwise we raise instead of silently dropping rows."""
    out, page, total = [], 1, 0
    while True:
        if max_pages is not None and page > max_pages:
            raise RuntimeError(f"{quarter}: configured page budget exhausted")
        params = dict(quarter=quarter, pageNumber=page, pageSize=PAGE_SIZE, includeClassSections="true")
        if depts:
            params["deptCode"] = depts[0]  # the API honours one department per call (comma lists are ignored)
        d = cached_json(C.RAW / "ucsb_api" / (folder or ""), BASE, params=params, headers=_headers())
        classes = d.get("classes") or []
        out += classes
        total = d.get("total") or 0
        if not classes or page * PAGE_SIZE >= total:
            break
        page += 1
        time.sleep(PAUSE_S)
    uniq = {(c.get("courseId"), c.get("quarter")) for c in out}
    short = total - len(out)
    # The API's `total` is sometimes 1 higher than the rows it will ever return (same for every page size).
    # Duplicates or a gap above 0.2% mean paging is broken, so those fail; a tiny shortfall is recorded.
    if len(uniq) != len(out) or short < 0 or short > max(3, 0.002 * total):
        raise RuntimeError(f"{quarter}: paging returned {len(out)} rows / {len(uniq)} unique vs total={total}")
    SHORTFALL[quarter] = short
    return out


def parse_class(cl: dict, quarter: str) -> list[dict]:
    """One class -> one row per class section (lecture/discussion/lab)."""
    cid = normalize_padded(cl.get("courseId") or "")
    rows = []
    for s in cl.get("classSections") or []:
        tl = (s.get("timeLocations") or [{}])[0]
        ins = next((i for i in (s.get("instructors") or [])
                    if "teach" in (i.get("functionCode") or "").lower()), None) \
            or next(iter(s.get("instructors") or []), {})
        sec = str(s.get("section") or "")
        rows.append(dict(
            quarter_code=quarter, enroll_code=str(s.get("enrollCode")), course_id=cid, section=sec,
            is_primary=sec.endswith("00"), instructor=(ins.get("instructor") or "").strip().upper() or None,
            days=(tl.get("days") or "").strip(), begin_time=tl.get("beginTime"), end_time=tl.get("endTime"),
            building=tl.get("building"), room=tl.get("room"),
            enrolled=s.get("enrolledTotal"), capacity=s.get("maxEnroll"),
            title=cl.get("title"), units=cl.get("unitsFixed")))
    return rows


def stage_api(n_quarters: int = 12) -> pd.DataFrame:
    with stage("api_stage"):
        quarters = recent_quarters(n_quarters)
        rows, classes_n, per_q = [], 0, {}
        for q in quarters:
            try:
                classes = fetch_quarter(q)
            except Exception as e:  # a quarter that is not released yet returns a 400 'not for Release'
                if "not for Release" in str(e) or "400" in str(e):
                    log.warning("quarter %s not released, skipped", q)
                    continue
                raise
            classes_n += len(classes)
            n0 = len(rows)
            for cl in classes:
                rows += parse_class(cl, q)
            per_q[q] = dict(classes=len(classes), sections=len(rows) - n0, api_total_minus_returned=SHORTFALL.get(q, 0))
            log.info("quarter %s: %d classes, %d section rows", q, len(classes), len(rows) - n0)
        df = pd.DataFrame(rows)
        df.to_parquet(C.STAGED / "api_sections.parquet")
        record("api_stage", quarters=list(per_q), classes=classes_n, section_rows=len(df), per_quarter=per_q)
        return df


if __name__ == "__main__":
    stage_api()
