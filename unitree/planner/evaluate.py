"""Generate + validate a plan for every parsed major (reports/planner.json)."""
from __future__ import annotations

import json
import time
from collections import Counter

from .. import config as C
from ..logutil import log, record, stage
from .plan import Planner, load_data, validate_plan


def compare_objectives(d, pl, rows, max_units, start) -> dict | None:
    """Same majors, same validator, objective='gpa' vs the default. Expected GPA comes from the forecast model, so this
    shows what the optimiser trades away (units, quarters, validity); the evidence that forecasts predict REAL grades is
    the backtest in reports/gpa_forecast.json."""
    if not d.gpa:
        return None
    pairs = []
    for r in rows:
        if r["status"] != "complete" or not r["valid"]:
            continue
        p0 = pl.generate(r["major_id"], set(), max_units=max_units, start=start, objective="fewest")
        p1 = pl.generate(r["major_id"], set(), max_units=max_units, start=start, objective="gpa")
        v1 = validate_plan(d, p1, set())
        pairs.append(dict(major_id=r["major_id"], valid_gpa_mode=v1["valid"], gpa_default=p0["expected_gpa"], gpa_opt=p1["expected_gpa"],
                          units_default=sum(q["units"] for q in p0["quarters"]), units_opt=sum(q["units"] for q in p1["quarters"]),
                          quarters_default=len(p0["quarters"]), quarters_opt=len(p1["quarters"]),
                          fell_back="objective_note" in p1, changed=sorted(c["course_id"] for q in p1["quarters"] for c in q["courses"]) != sorted(c["course_id"] for q in p0["quarters"] for c in q["courses"])))
    if not pairs:
        return None
    ok = [x for x in pairs if x["valid_gpa_mode"] and x["gpa_default"] is not None and x["gpa_opt"] is not None]
    ch = [x for x in ok if x["changed"]]
    mean = lambda xs, k: round(sum(x[k] for x in xs) / len(xs), 3) if xs else None  # noqa: E731
    return dict(majors_compared=len(pairs), valid_in_gpa_mode=sum(x["valid_gpa_mode"] for x in pairs),
                fell_back_to_default=sum(x["fell_back"] for x in pairs), plans_that_differ=len(ch),
                mean_expected_gpa_default=mean(ok, "gpa_default"), mean_expected_gpa_gpa_mode=mean(ok, "gpa_opt"),
                mean_expected_gpa_gain_where_different=round(mean(ch, "gpa_opt") - mean(ch, "gpa_default"), 3) if ch else None,
                mean_extra_units_where_different=round(mean(ch, "units_opt") - mean(ch, "units_default"), 2) if ch else None,
                mean_extra_quarters_where_different=round(mean(ch, "quarters_opt") - mean(ch, "quarters_default"), 2) if ch else None,
                per_major=pairs)


def run(max_units: float = 18, start: str = "20271") -> dict:
    with stage("planner_eval"):
        d = load_data()
        pl = Planner(d)
        rows, t0 = [], time.perf_counter()
        for mid, m in sorted(d.majors.items()):
            if m["status"] == "failed":
                continue
            t1 = time.perf_counter()
            try:
                plan = pl.generate(mid, set(), max_units=max_units, start=start)
                v = validate_plan(d, plan, set())
            except Exception as e:  # a crash is a failure, recorded not hidden
                plan, v = {"quarters": [], "skipped_requirements": [], "units_assumed_for": []}, dict(valid=False, errors=[f"crash: {e!r}"])
            rows.append(dict(major_id=mid, name=m["name"], status=m["status"], valid=bool(v["valid"] and plan["quarters"]),
                             errors=v["errors"][:5], n_quarters=len(plan["quarters"]),
                             total_units=sum(q["units"] for q in plan["quarters"]),
                             skipped=len(plan["skipped_requirements"]), uses_new_course_assumption=bool(plan.get("new_course_assumptions")), units_assumed=len(plan["units_assumed_for"]),
                             seconds=round(time.perf_counter() - t1, 3)))
        out = dict(max_units_per_quarter=max_units, start_quarter=start, total_seconds=round(time.perf_counter() - t0, 2))
        out["gpa_mode"] = compare_objectives(d, pl, rows, max_units, start)
        for status in ("complete", "partial"):
            r = [x for x in rows if x["status"] == status]
            out[status] = dict(majors=len(r), valid=sum(x["valid"] for x in r),
                               valid_pct=round(100 * sum(x["valid"] for x in r) / len(r), 1) if r else None)
        reasons = Counter(e.split(":")[0] if e.startswith("crash") else e.split(" ")[0] + " " + (e.split(" ")[1] if len(e.split(" ")) > 1 else "")
                          for x in rows if not x["valid"] for e in x["errors"][:1])
        out["plans_using_new_course_assumption"] = sum(x.get("uses_new_course_assumption", False) for x in rows if x["valid"])
        out["failure_first_error_kinds"] = dict(reasons.most_common(8))
        out["failures"] = [x for x in rows if not x["valid"]][:15]
        out["per_major"] = rows
        (C.REPORTS / "planner.json").write_text(json.dumps(out, indent=1))
        record("planner_eval", **{k: out[k] for k in ("complete", "partial", "total_seconds")})
        log.info("planner: complete=%s partial=%s", out["complete"], out["partial"])
        return out


if __name__ == "__main__":
    run()
