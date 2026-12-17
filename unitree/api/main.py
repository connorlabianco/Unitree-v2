"""FastAPI backend. Everything is read from Postgres."""
from __future__ import annotations

import json
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import create_engine, text

from .. import config as C
from ..ids import squash
from ..planner.plan import Data, Planner, load_data, offered, validate_plan
from ..planner.risk import simulate
from ..prereq.tree import clean_text, satisfied

STATE: dict = {}
FRONTEND = Path(__file__).resolve().parent.parent.parent / "frontend"


@asynccontextmanager
async def lifespan(app: FastAPI):
    eng = create_engine(C.DATABASE_URL, pool_pre_ping=True)
    STATE["eng"] = eng
    STATE["data"] = load_data(eng)
    STATE["planner"] = Planner(STATE["data"])
    yield
    eng.dispose()


app = FastAPI(title="UniTree v2", version="2.0.0", lifespan=lifespan)


def D() -> Data:
    return STATE["data"]


def q(sql: str, **kw):
    with STATE["eng"].connect() as cx:
        return [dict(r._mapping) for r in cx.execute(text(sql), kw)]


def num(x):
    return None if x is None else float(x)


def others(tree) -> list[str]:
    if tree is None:
        return []
    if "op" in tree:
        return [o for a in tree["args"] for o in others(a)]
    return [clean_text(tree["other"])] if "other" in tree else []


@app.get("/api/health")
def health():
    return {"status": "ok", "courses": len(D().known), "majors": len(D().majors)}


@app.get("/api/courses/search")
def search_courses(q_: str = Query(..., alias="q", min_length=1), limit: int = Query(20, ge=1, le=100),
                   with_prereqs_only: bool = False):
    """Search by course id ('cmpsc 130') or title words."""
    term = squash(q_)
    rows = q("""select course_id, title, units_min, units_max, level_band from courses
                where in_catalog and (course_id ilike :p or replace(course_id,' ','') ilike :p2 or title ilike :t)
                order by (course_id ilike :p) desc, course_id limit :n""",
             p=f"{term}%", p2=f"{term.replace(' ', '')}%", t=f"%{q_.strip()}%", n=limit)
    if with_prereqs_only:
        rows = [r for r in rows if r["course_id"] in D().trees]
    return [dict(r, units_min=num(r["units_min"]), units_max=num(r["units_max"])) for r in rows]


@app.get("/api/courses/{course_id:path}")
def course_detail(course_id: str):
    cid = squash(course_id)
    c = q("select * from courses where course_id = :c", c=cid)
    if not c:
        raise HTTPException(404, f"unknown course {cid}")
    c = c[0]
    hist = q("""select o.quarter_code, qq.name as quarter, qq.year, o.in_grades, o.in_api, o.n_sections
                from course_offerings o join quarters qq using (quarter_code) where o.course_id = :c
                order by qq.idx""", c=cid)
    by_q = q("select quarter_name, years_offered, years_in_span, offer_rate from v_offering_freq_by_qtr where course_id = :c order by q", c=cid)
    pred = q("select quarter_code, prob, predicted, source from offering_predictions where course_id = :c order by quarter_code", c=cid)
    stats = q("""select s.level, s.instructor_id, i.name_key as instructor, s.n_students, s.n_quarters, s.hidden,
                        s.gpa, s.gpa_lo, s.gpa_hi, s.pct_a, s.pct_a_lo, s.pct_a_hi, s.gpa_shrunk, s.gpa_shrunk_lo, s.gpa_shrunk_hi,
                        s.pct_a_shrunk, s.pct_a_shrunk_lo, s.pct_a_shrunk_hi
                 from grade_stats s left join instructors i using (instructor_id)
                 where s.course_id = :c order by s.level, s.hidden, s.gpa_shrunk desc nulls last, i.name_key""", c=cid)  # best shrunk GPA first

    def clean(r):
        if r["hidden"]:  # too few students: show only that the cell exists
            return dict(instructor=r["instructor"], n_students=r["n_students"], hidden=True)
        return {k: (num(v) if k.startswith(("gpa", "pct")) else v) for k, v in r.items() if k not in ("level", "instructor_id")}
    course_stats = next((clean(r) for r in stats if r["level"] == "course"), None)
    tree = D().trees.get(cid)
    dependents = q("select dependent from v_prereq_course_edges where requires = :c order by dependent limit 50", c=cid)
    bott = q("select direct_dependents, transitive_dependents from v_bottleneck_courses where course_id = :c", c=cid)
    return dict(
        course=dict(c, units_min=num(c["units_min"]), units_max=num(c["units_max"])),
        prerequisite_text=(q("select text from prereq_raw where course_id = :c", c=cid) or [{"text": None}])[0]["text"],
        prerequisite_tree=tree, unchecked_conditions=others(tree),
        offering_history=hist, offering_rate_by_quarter_of_year=[dict(r, offer_rate=num(r["offer_rate"])) for r in by_q],
        offering_predictions=[dict(r, prob=num(r["prob"])) for r in pred],
        grades=dict(
            note="Historical context from Daily Nexus registrar data (classes with >=5 students). Instructors are sorted by "
                 "their shrunk GPA (highest first); values are shrunk toward the course mean so small classes are not over-read, intervals are 95% bootstrap CIs, "
                 "and cells under 10 students are hidden.",
            course=course_stats, by_instructor=[clean(r) for r in stats if r["level"] == "instructor_course"]),
        required_by=[r["dependent"] for r in dependents], bottleneck=bott[0] if bott else None)


class EligibleIn(BaseModel):
    completed: list[str] = []
    major_id: str | None = None
    quarter: str = Field("20271", pattern=r"^\d{4}[1-4]$")
    taking_now: list[str] = []
    level: str | None = Field(None, description="lower | upper | grad")
    only_offered: bool = True
    subject: str | None = Field(None, description="e.g. CMPSC")
    limit: int = Field(200, ge=1, le=1000)
    offset: int = Field(0, ge=0)


@app.post("/api/eligible")
def eligible(body: EligibleIn):
    d = D()
    have = {squash(c) for c in body.completed}
    taking = {squash(c) for c in body.taking_now}
    pool: set[str] | None = None
    if body.major_id:
        if body.major_id not in d.majors:
            raise HTTPException(404, "unknown major")
        rows = q("select distinct course_id from major_requirements where major_id = :m", m=body.major_id)
        pool = {r["course_id"] for r in rows}
    out = []
    subj = squash(body.subject) if body.subject else None
    for cid in d.catalog:
        if cid in have or (pool is not None and cid not in pool):
            continue
        if subj and cid.rsplit(" ", 1)[0] != subj:
            continue
        meta = d.meta[cid]
        if body.level and meta["level"] != body.level:
            continue
        ok, src, prob = offered(d, cid, body.quarter)
        if body.only_offered and not ok:
            continue
        tree = d.trees.get(cid)
        if satisfied(tree, have, taking, other_ok=True):
            out.append(dict(course_id=cid, title=meta["title"], units=d.units.get(cid), offered_prob=round(prob, 3),
                            offering_source=src, unchecked_conditions=others(tree)))
    out.sort(key=lambda r: r["course_id"])
    return dict(quarter=body.quarter, total=len(out), offset=body.offset, courses=out[body.offset: body.offset + body.limit],
                note="Non-course conditions (standing, consent, major restrictions) are listed but not checked.")


@app.get("/api/majors")
def majors():
    return [dict(major_id=k, name=v["name"], parse_status=v["status"]) for k, v in sorted(D().majors.items(), key=lambda kv: kv[1]["name"])
            if v["status"] != "failed"]


class PlanIn(BaseModel):
    major_id: str
    completed: list[str] = []
    max_units: float = Field(18, ge=4, le=24)
    start: str = Field("20271", pattern=r"^\d{4}[1-4]$")
    summer: bool = False
    objective: str = Field("fewest", pattern="^(fewest|gpa)$")  # 'gpa': choose among interchangeable options by forecast GPA


@app.post("/api/plan")
def plan(body: PlanIn):
    d = D()
    if body.major_id not in d.majors:
        raise HTTPException(404, "unknown major")
    done = {squash(c) for c in body.completed}
    with PLANNER_LOCK:  # Planner keeps per-call state (objective, ban list); never share it between threads
        p = STATE["planner"].generate(body.major_id, done, max_units=body.max_units, start=body.start, summer=body.summer,
                                      objective=body.objective)
    v = validate_plan(d, p, done)
    return dict(plan=p, validation=v, assumptions=[
        "Offerings: the published UCSB schedule for the latest published quarter, the calibrated offering model (offered when probability >= 0.5) for the next 12 quarters, then 'ran in >=1 of the last 3 same-quarter occurrences'.",
        "Prerequisite conditions that are not courses (standing, consent, major restriction) are not checked."]
        + ([f"New catalog courses with no schedule history are assumed to be offered: {', '.join(p['new_course_assumptions'])}. Confirm with the department."]
           if p.get("new_course_assumptions") else [])
        + (["Expected GPA is the forecast mean GPA of past students in each course (a course average, not a prediction of your grade); "
            "see the README for how well such forecasts held up on later quarters."] if p.get("expected_gpa") is not None else [])
        + (["This major has requirement rules the catalog does not enumerate (see skipped_requirements); they are not planned."]
           if p["skipped_requirements"] else []))


RISK_CACHE: dict = {}
PLANNER_LOCK = threading.Lock()


def recalibrated_probs(prob: dict) -> dict:
    """Apply the monotone map fit on validation placed cells (reports/schedule_risk_recal.json); identity if it is absent."""
    f = C.REPORTS / "schedule_risk_recal.json"
    if not f.exists() or not prob:
        return prob
    import numpy as np
    m = json.loads(f.read_text())
    ks = list(prob)
    v = np.interp(np.fromiter(prob.values(), float, len(ks)), m["x"], m["y"])
    return dict(zip(ks, np.clip(v, 0.0, 1.0).tolist()))


class RiskIn(PlanIn):
    samples: int = Field(300, ge=50, le=300)  # capped: one simulation is CPU-bound (about 20 s for the longest majors)


@app.post("/api/plan/risk")
def plan_risk(body: RiskIn):
    """Schedule risk for the generated plan: sampled offering scenarios, replanning when a planned course does not run.
    Past offering patterns only. It says nothing about seats, grades, petitions or catalog changes, and it is not the
    chance that a particular student graduates."""
    d = D()
    if body.major_id not in d.majors:
        raise HTTPException(404, "unknown major")
    done = {squash(c) for c in body.completed}
    probs = recalibrated_probs(d.prob)
    done = {c for c in done if c in d.known}  # unknown ids cannot change the result, so they must not change the cache key
    key = (body.major_id, tuple(sorted(done)), body.max_units, body.start, body.summer, body.samples)
    if key not in RISK_CACHE:
        if not PLANNER_LOCK.acquire(timeout=3):  # one simulation at a time; others get a clear 429 instead of piling up
            raise HTTPException(429, "the schedule-risk simulator is busy, try again in a few seconds")
        try:
            if len(RISK_CACHE) > 200:
                RISK_CACHE.clear()
            RISK_CACHE[key] = simulate(STATE["planner"], body.major_id, done, body.start, probs, S=body.samples,
                                       max_units=body.max_units, summer=body.summer)
        finally:
            PLANNER_LOCK.release()
    r = RISK_CACHE[key]
    rep = C.REPORTS / "schedule_risk.json"
    meta = json.loads(rep.read_text()) if rep.exists() else {}
    last = r.get("planned_last_quarter")
    in_range = bool(last) and last <= max({k[1] for k in d.prob}, default="0")   # backtest only covered plans inside the model's 12-quarter window
    return dict(risk=r, simulated_objective="fewest", objective_requested=body.objective, in_validated_range=in_range, validated=meta.get("label_plan_risk") == "validated", status=meta.get("label_plan_risk", "not backtested"),
                disclaimer="Schedule risk from past offering patterns only. It ignores seats, waitlists, grades, petitions and catalog changes, "
                           "and is not the chance that a student graduates. Probabilities come from a model trained on grade-record offerings and "
                           "recalibrated on validation quarters; backtest results are in the README.")


@app.get("/api/stats")
def stats():
    """Measured numbers produced by the pipeline (the same files the README is generated from)."""
    out = {}
    for f in ("pipeline", "grades", "offering", "planner", "prereq_eval", "coverage"):
        fp = C.REPORTS / f"{f}.json"
        if fp.exists():
            v = json.loads(fp.read_text())
            if f == "planner":
                v.pop("per_major", None)
            if f == "prereq_eval":
                v = [{k: x for k, x in r.items() if k != "failures"} for r in v]
            out[f] = v
    return out


@app.get("/")
def index():
    return FileResponse(FRONTEND / "index.html")


if FRONTEND.exists():
    app.mount("/static", StaticFiles(directory=FRONTEND), name="static")
