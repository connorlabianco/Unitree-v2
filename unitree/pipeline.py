"""End-to-end pipeline: raw -> staged -> clean -> derived. Every stage is idempotent and rerunnable;
raw HTTP responses are cached under data/raw so a rerun makes no network calls.

    python -m unitree.pipeline            # everything (API stage runs only if UCSB_API_KEY is set)
    python -m unitree.pipeline --from load   # resume from a stage
"""
from __future__ import annotations

import argparse
import time

from . import config as C
from .logutil import log, record


def stages(has_key: bool):
    from .etl import catalog, grades, load, majors, ucsb_api
    from .models import gpa, offering
    from .planner import evaluate as planner_eval
    from .prereq import auto_eval, evaluate as prereq_evaluate
    from .prereq import load as prereq_load
    from .stats import grades as grade_stats
    s = [("catalog", catalog.stage_catalog), ("grades", grades.stage_grades)]
    if has_key:
        s.append(("api", ucsb_api.stage_api))
    return s + [("majors", majors.stage_majors), ("load", load.load_all), ("prereq", prereq_load.load_prereqs),
                ("prereq_eval", lambda: (prereq_evaluate.main(), auto_eval.run())),
                ("grade_stats", grade_stats.run), ("offering", offering.run), ("gpa_forecast", gpa.run), ("planner", planner_eval.run)]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="start", default=None)
    a = ap.parse_args()
    ss = stages(bool(C.UCSB_API_KEY))
    names = [n for n, _ in ss]
    todo = ss[names.index(a.start):] if a.start else ss
    if not a.start:
        (C.REPORTS / "pipeline.json").unlink(missing_ok=True)
    t0 = time.perf_counter()
    for n, fn in todo:
        t = time.perf_counter()
        fn()
        log.info("== %s finished in %.1fs", n, time.perf_counter() - t)
    record("pipeline_total", runtime_s=round(time.perf_counter() - t0, 1), stages_run=[n for n, _ in todo],
           api_stage_ran=bool(C.UCSB_API_KEY))


if __name__ == "__main__":
    main()
