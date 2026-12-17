"""Measure engineering facts about the repo and write reports/engineering_stats.json.

Everything here is measured by running code (line counts, test collection, timed calls). Latencies are wall-clock on the
machine that runs the script (a shared 2-core container), warm cache, in-process via FastAPI's TestClient (no network).
Run: python scripts/engineering_stats.py
"""
from __future__ import annotations

import json
import platform
import statistics as st
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine, text  # noqa: E402

from unitree import config as C  # noqa: E402


def loc(globs: list[str]) -> dict:
    files = [p for g in globs for p in ROOT.glob(g) if "__pycache__" not in p.parts]
    lines = 0
    for p in files:
        lines += sum(1 for ln in p.read_text(errors="ignore").splitlines() if ln.strip())
    return dict(files=len(files), nonblank_lines=lines)


def pct(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))]


def timed(fn, n: int) -> dict:
    ts = []
    for _ in range(n):
        t = time.perf_counter()
        fn()
        ts.append((time.perf_counter() - t) * 1000)
    return dict(n=n, median_ms=round(st.median(ts), 1), p95_ms=round(pct(ts, 0.95), 1), max_ms=round(max(ts), 1))


def main() -> dict:
    out: dict = dict(python=platform.python_version(), cpu_count=__import__("os").cpu_count(),
                     note="in-process timings on a shared 2-core container, warm cache, no network")
    out["code"] = dict(
        python_package=loc(["unitree/**/*.py"]), scripts=loc(["scripts/*.py"]), tests=loc(["tests/*.py"]),
        frontend=loc(["frontend/*.js", "frontend/*.html", "frontend/*.css"]), sql=loc(["sql/*.sql"]))
    r = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q"], cwd=ROOT, capture_output=True, text=True)
    last = [ln for ln in r.stdout.splitlines() if "test" in ln and ("collected" in ln or "selected" in ln or " tests" in ln)]
    out["tests_collected"] = int(last[-1].split()[0]) if last else None
    eng = create_engine(C.DATABASE_URL)
    with eng.connect() as con:
        out["database"] = dict(
            size_mb=round(float(con.execute(text("select pg_database_size(current_database())/1048576.0")).scalar()), 1),
            tables=con.execute(text("select count(*) from information_schema.tables where table_schema='public' and table_type='BASE TABLE'")).scalar(),
            views=con.execute(text("select count(*) from information_schema.views where table_schema='public'")).scalar(),
            offering_probs_rows=con.execute(text("select count(*) from offering_probs")).scalar())
    from fastapi.testclient import TestClient

    from unitree.api.main import app
    with TestClient(app) as c:
        majors = c.get("/api/majors").json()
        ok = [m for m in majors if m.get("plan_status", m.get("status")) in (None, "complete") or True]
        cs = next(m["major_id"] for m in majors if m["name"].startswith("Computer Science - BS"))
        short = "BA_PRCOM"
        body = dict(major_id=cs, completed=[], start="20271")
        lat = dict(
            health=timed(lambda: c.get("/api/health"), 30),
            majors=timed(lambda: c.get("/api/majors"), 30),
            course_search=timed(lambda: c.get("/api/courses/search", params=dict(q="machine learning")), 30),
            course_detail=timed(lambda: c.get("/api/courses/CMPSC 130A"), 30),
            plan_cs_bs=timed(lambda: c.post("/api/plan", json=body), 30),
            plan_cs_bs_gpa_mode=timed(lambda: c.post("/api/plan", json=dict(body, objective="gpa")), 30),
            eligible=timed(lambda: c.post("/api/eligible", json=dict(major_id=cs, completed=["MATH 3A", "MATH 3B"])), 30))
        n_risk = 8
        t0 = time.perf_counter()
        c.post("/api/plan/risk", json=dict(major_id=short, completed=[], start="20271", samples=300))
        first = (time.perf_counter() - t0) * 1000
        lat["schedule_risk_300_scenarios_first_call"] = dict(n=1, median_ms=round(first, 1))
        lat["schedule_risk_cached"] = timed(lambda: c.post("/api/plan/risk", json=dict(major_id=short, completed=[], start="20271", samples=300)), n_risk)
        out["api_latency"] = lat
        del ok
    from unitree.planner.plan import Planner, load_data
    t = time.perf_counter()
    d = load_data()
    out["planner_load_data_s"] = round(time.perf_counter() - t, 2)
    pl = Planner(d)
    rep = json.loads((C.REPORTS / "planner.json").read_text())
    ids = [r["major_id"] for r in rep["per_major"] if r.get("valid")]
    ts = []
    for mid in ids:
        t = time.perf_counter()
        pl.generate(mid, set(), start="20271")
        ts.append((time.perf_counter() - t) * 1000)
    out["planner_generate_ms"] = dict(majors=len(ids), median=round(st.median(ts), 2), p95=round(pct(ts, 0.95), 2), max=round(max(ts), 2))
    rt = {}
    for name in ("offering", "gpa_forecast", "schedule_risk", "pipeline"):
        f = C.REPORTS / f"{name}.json"
        if f.exists():
            rt[name] = json.loads(f.read_text())
    out["runtimes_s"] = dict(
        offering_full_backtest=rt["offering"].get("runtime_s"),
        schedule_risk_backtest=rt["schedule_risk"].get("counts", {}).get("runtime_s"),
        api_stage=rt["pipeline"]["api_stage"]["runtime_s"], grade_stats=rt["pipeline"]["grade_stats"]["runtime_s"],
        gpa_forecast=rt["pipeline"]["gpa_forecast"]["runtime_s"], load_clean=rt["pipeline"]["load_clean"]["runtime_s"])
    (C.REPORTS / "engineering_stats.json").write_text(json.dumps(out, indent=1))
    return out


if __name__ == "__main__":
    print(json.dumps(main(), indent=1))
