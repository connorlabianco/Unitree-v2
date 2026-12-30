"""Download the published class schedule and recent enrollment from the UCSB API and write site/data/schedule.json.

    python scripts/update_schedule.py            # needs UCSB_API_KEY in .env or the environment
    python scripts/update_schedule.py --cached   # rebuild from responses already downloaded

Run it when a new schedule is published, and during registration to refresh the seat counts. For published quarters the site file holds every
class that was not cancelled, graduate ones included, because a student may be enrolled in any of them: title, units, GE areas, and each
lecture's time, instructor and seats on the day of the download. For past quarters it holds only how often a course filled.
The key is sent to api.ucsb.edu in a header and is never written to a file."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import statistics
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from unitree import config as C  # noqa: E402
from unitree.etl import http  # noqa: E402
from unitree.etl.ucsb_api import fetch_quarter  # noqa: E402
from unitree.ids import index_to_code, level_band, normalize_padded, quarter_index, split_id  # noqa: E402

FULL, SMALL, HISTORY = 0.95, 10, 12      # full at 95% of seats; ignore classes under 10 seats; three years of quarters
RAW = C.RAW / "ucsb_api"


def lectures(cl: dict) -> list[dict]:
    """Primary sections (the ones students enroll in first) that were not cancelled"""
    out = []
    for s in cl.get("classSections") or []:
        if not str(s.get("section") or "").endswith("00") or (s.get("courseCancelled") or "").strip():
            continue
        who = [i["instructor"].strip() for i in s.get("instructors") or [] if i.get("instructor") and "in charge" in (i.get("functionCode") or "") and "not in charge" not in i["functionCode"]]
        times = [[(t.get("days") or "").replace(" ", ""), t["beginTime"], t["endTime"]] for t in s.get("timeLocations") or [] if t.get("beginTime") and (t.get("days") or "").strip()]
        out.append(dict(who=who, times=times, enrolled=s.get("enrolledTotal") or 0, seats=s.get("maxEnroll") or 0, closed=(s.get("classClosed") or "").strip() == "Y",
                        sections=sum(1 for x in cl["classSections"] if str(x.get("section") or "")[:2] == str(s["section"])[:2]) - 1))
    return out


GE = {"A1", "A2", "B", "C", "D", "E", "F", "G"}


def facts(cl: dict) -> list:
    """[title, units or lowest units, highest units, general areas, special areas]"""
    ge = {(g.get("geCode") or "").strip() for g in cl.get("generalEducation") or [] if (g.get("geCollege") or "").strip() in ("L&S", "UCSB")}
    lo, hi = cl.get("unitsVariableLow"), cl.get("unitsVariableHigh")
    fixed = cl.get("unitsFixed")
    return [(cl.get("title") or "").strip(), fixed if fixed is not None else lo or 0, fixed if fixed is not None else hi or lo or 0, sorted(ge & GE), sorted(ge & {"WRT", "QNT", "NWC", "EUR", "ETH", "AMH"})]


def undergraduate(cid: str) -> bool:
    return level_band(split_id(cid)[1]) in ("lower", "upper")


def fill_rates(quarters: dict[str, list[dict]]) -> dict[str, list[tuple[str, float]]]:
    """Share of seats taken in each past quarter a course ran, all lectures together"""
    out = defaultdict(list)
    for q, classes in sorted(quarters.items()):
        for cl in classes:
            cid, ls = normalize_padded(cl.get("courseId") or ""), lectures(cl)
            seats = sum(x["seats"] for x in ls)
            if undergraduate(cid) and seats >= SMALL:
                out[cid].append((q, sum(x["enrolled"] for x in ls) / seats))
    return out


def persistence(rates: dict, test: str) -> dict:
    """Does filling up in earlier quarters predict filling up in a later one?"""
    cells = defaultdict(list)
    for obs in rates.values():
        before, after = [r for q, r in obs if q < test], [r for q, r in obs if q == test]
        if len(before) >= 2 and after:
            share = sum(r >= FULL for r in before) / len(before)
            cells["usually" if share >= 2 / 3 else "sometimes" if share > 0 else "never"].append(after[0] >= FULL)
    return {k: dict(courses=len(v), filled=sum(v) / len(v)) for k, v in sorted(cells.items())}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--cached", action="store_true", help="do not contact the API")
    ap.add_argument("--schedule-output", type=Path, default=ROOT / "site/data/schedule.json")
    ap.add_argument("--report-output", type=Path, default=C.REPORTS / "schedule.json")
    args = ap.parse_args()
    cached = args.cached
    today = dt.date.today()
    now = quarter_index(f"{today.year}{(today.month - 1) // 3 + 1}")
    if cached:
        def offline(*_a, **_k):
            raise ConnectionError("not downloaded")
        http._do = offline
        os.environ.setdefault("UCSB_API_KEY", "not used")
    else:                                                              # seat counts change daily, so current quarters are fetched again
        shutil.rmtree(RAW / "now", ignore_errors=True)
    past, ahead = {}, {}
    for i in range(now - HISTORY, now + 4):
        q = index_to_code(i)
        try:
            classes = fetch_quarter(q, folder="now" if i >= now else None)
        except Exception as e:                                         # a quarter that is not published yet answers 400
            if "400" in str(e) or cached:
                continue
            raise
        (ahead if i > now else past)[q] = classes
        print(f"{q}: {len(classes)} classes")
    if not past or not ahead:
        raise SystemExit("No published quarter or no past quarters found; the existing schedule.json was left as it is.")
    rates = fill_rates(past)
    as_of = dt.date.fromtimestamp(max(f.stat().st_mtime for f in (RAW / "now").glob("*.json"))).isoformat()
    courses = {}
    for cid, obs in sorted(rates.items()):
        courses[cid] = [sum(r >= FULL for _, r in obs), len(obs), round(min(1.2, statistics.median(r for _, r in obs)), 2)]
    published, classes_now = {}, {}
    for q, classes in ahead.items():
        rows = published[q] = {}
        for cl in classes:
            cid = normalize_padded(cl.get("courseId") or "")
            if ls := lectures(cl):
                classes_now[cid] = facts(cl)
                rows.setdefault(cid, []).extend([x["times"], x["who"], x["enrolled"], x["seats"], int(x["closed"])] for x in ls)
    out = dict(as_of=as_of, fill=courses, published=published, classes=classes_now)

    last = max(q for q in past if q[4] != "3")
    under = {q: {c: ls for c, ls in r.items() if undergraduate(c)} for q, r in published.items()}
    full_now = {q: sum(all(x[3] and x[2] >= x[3] or x[4] for x in ls) for ls in r.values()) for q, r in under.items()}
    seats = {q: (sum(x[2] for ls in r.values() for x in ls), sum(x[2] for ls in r.values() if all(y[3] and y[2] >= y[3] or y[4] for y in ls) for x in ls)) for q, r in under.items()}
    report = dict(as_of=as_of, past_quarters=sorted(past), published={q: len(r) for q, r in under.items()}, all_classes={q: len(r) for q, r in published.items()},
                  share_of_enrollment_in_full_classes={q: b / a for q, (a, b) in seats.items()}, full_on_download_day=full_now, courses_with_fill_history=len(courses),
                  usually_fill=sum(a / b >= 2 / 3 and b >= 2 for a, b, _ in courses.values()), tested_on=last, filled_later_by_history=persistence(rates, last),
                  definition=dict(full_share_of_seats=FULL, min_seats=SMALL, usually="full in at least two thirds of at least two past quarters"))
    # Construct both complete objects before changing either output.
    for path, payload in ((args.schedule_output, out), (args.report_output, report)):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, separators=(",", ":") if path == args.schedule_output else None,
                                   indent=None if path == args.schedule_output else 1))
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
