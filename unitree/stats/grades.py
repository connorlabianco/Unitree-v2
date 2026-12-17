"""Grade statistics: bootstrap CIs + empirical-Bayes shrinkage.

Input is the Daily Nexus per-(course, instructor, quarter) grade COUNTS. Per-student grades are
not published, so the bootstrap resamples students from each cell's empirical grade distribution
(a multinomial draw), which is exactly the nonparametric bootstrap of the student-level data.

Shrinkage (instructor within course): theta_i = (n_i * xbar_i + k * mu_c) / (n_i + k), with
k = sigma2 / tau2: sigma2 = within-cell student variance, tau2 = between-instructor variance of true
means within a course (method of moments). Small classes are pulled toward their course mean.
Validation: instructor means estimated on EARLIER quarters predict the SAME instructor's LATER
quarters; MSE of raw vs shrunk estimates is reported (reports/grades.json).
Display rule: cells with fewer than MIN_N letter-graded students are hidden.
The API lists instructors by shrunk GPA, highest first; wide intervals mean the ordering between close neighbours is not reliable."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
from sqlalchemy import create_engine, text

from .. import config as C
from ..etl.load import copy_df
from ..logutil import log, record, stage

MIN_N = 10
B = 2000
SEED = 20260101
# letter-grade columns -> grade points (UCSB scale; A+ counts as 4.0)
POINTS = {"ap": 4.0, "a": 4.0, "am": 3.7, "bp": 3.3, "b": 3.0, "bm": 2.7, "cp": 2.3, "c": 2.0,
          "cm": 1.7, "dp": 1.3, "d": 1.0, "dm": 0.7, "f": 0.0}
GRADE_COLS = list(POINTS)
PTS = np.array([POINTS[c] for c in GRADE_COLS])
IS_A = np.array([c in ("ap", "a", "am") for c in GRADE_COLS])


def moments(counts: np.ndarray) -> tuple[float, float, float, float]:
    """(mean gpa, var gpa, pct_a, n) of a count vector over GRADE_COLS."""
    n = counts.sum()
    if n == 0:
        return np.nan, np.nan, np.nan, 0.0
    m = (counts * PTS).sum() / n
    v = (counts * (PTS - m) ** 2).sum() / n
    return m, v, counts[IS_A].sum() / n, float(n)


def bootstrap(counts: np.ndarray, rng: np.random.Generator, b: int = B):
    """Return (gpa_samples, pct_a_samples) from b multinomial resamples of the n students."""
    n = int(counts.sum())
    draws = rng.multinomial(n, counts / n, size=b)
    return draws @ PTS / n, draws[:, IS_A].sum(1) / n


def ci(x: np.ndarray) -> tuple[float, float]:
    return tuple(np.percentile(x, [2.5, 97.5]))


def check_gpa_reconstruction(gd: pd.DataFrame) -> dict:
    """Do the grade counts reproduce the published avgGPA? (data-quality evidence for the stats)"""
    ok = gd[gd.n_letter > 0]
    calc = (ok[GRADE_COLS].values * PTS).sum(1) / ok[GRADE_COLS].values.sum(1)
    diff = np.abs(calc - ok.avg_gpa.astype(float).values)
    cnt_match = (ok[GRADE_COLS].sum(1) == ok.n_letter).mean()
    return dict(rows_checked=len(ok), pct_rows_gpa_within_0p01=round(float((diff < 0.01).mean() * 100), 2),
                pct_rows_counts_sum_to_n_letter=round(float(cnt_match * 100), 2),
                max_abs_diff=round(float(diff.max()), 4))


def eb_k(cells: pd.DataFrame, value: str, var: str) -> float:
    """k = sigma2/tau2 by method of moments over instructor-in-course cells (courses with >=2 instructors)."""
    g = cells[cells.groupby("course_id").instructor_id.transform("nunique") >= 2]
    mu_c = g.groupby("course_id").apply(lambda d: np.average(d[value], weights=d.n), include_groups=False)
    g = g.assign(mu=g.course_id.map(mu_c))
    sigma2 = np.average(g[var], weights=g.n)
    excess = (g[value] - g.mu) ** 2 - g[var] / g.n  # E[(xbar-mu)^2] = tau2 + sigma2/n
    tau2 = max(float(np.average(excess, weights=g.n)), 1e-9)
    return float(sigma2 / tau2)


def run() -> dict:
    eng = create_engine(C.DATABASE_URL)
    with stage("grade_stats"):
        with eng.connect() as cx:
            gd = pd.read_sql(text("select g.*, q.idx from grade_distributions g join quarters q using (quarter_code)"), cx)
        rec = {"reconstruction_check": check_gpa_reconstruction(gd)}
        rng = np.random.default_rng(SEED)
        gd[GRADE_COLS] = gd[GRADE_COLS].fillna(0).astype(int)

        ic = gd.groupby(["course_id", "instructor_id"])[GRADE_COLS].sum()
        nq_ic = gd.groupby(["course_id", "instructor_id"]).size()
        co = gd.groupby("course_id")[GRADE_COLS].sum()
        nq_co = gd.groupby("course_id").size()

        def cell_table(frame, nq, keys):
            M = frame.values
            n = M.sum(1)
            mean = (M * PTS).sum(1) / np.where(n == 0, np.nan, n)
            var = (M * (PTS - mean[:, None]) ** 2).sum(1) / np.where(n == 0, np.nan, n)
            pa = M[:, IS_A].sum(1) / np.where(n == 0, np.nan, n)
            t = frame.index.to_frame(index=False) if isinstance(frame.index, pd.MultiIndex) else frame.index.to_frame(name=keys[0], index=False)
            t = t.assign(n=n, gpa=mean, var=var, pct_a=pa, n_quarters=nq.values)
            return t[t.n > 0].reset_index(drop=True), M[t.n.values > 0]

        co_t, co_M = cell_table(co, nq_co, ["course_id"])
        ic_t, ic_M = cell_table(ic, nq_ic, ["course_id", "instructor_id"])
        mu_gpa = co_t.set_index("course_id").gpa
        mu_pa = co_t.set_index("course_id").pct_a
        ic_t["var_a"] = ic_t.pct_a * (1 - ic_t.pct_a)
        k_gpa = eb_k(ic_t, "gpa", "var")
        k_pa = eb_k(ic_t.assign(var=ic_t.var_a), "pct_a", "var")
        rec.update(k_gpa=round(k_gpa, 2), k_pct_a=round(k_pa, 2), min_n_display=MIN_N, bootstrap_draws=B, seed=SEED)

        rows = []
        for level, t, M in (("course", co_t, co_M), ("instructor_course", ic_t, ic_M)):
            for i, r in enumerate(t.itertuples(index=False)):
                n = int(r.n)
                hidden = n < MIN_N
                d = dict(level=level, course_id=r.course_id,
                         instructor_id=getattr(r, "instructor_id", None) if level != "course" else None,
                         n_students=n, n_quarters=int(r.n_quarters), hidden=hidden)
                if not hidden:
                    g, a = bootstrap(M[i], rng)
                    d.update(gpa=r.gpa, pct_a=r.pct_a, **dict(zip(("gpa_lo", "gpa_hi"), ci(g))),
                             **dict(zip(("pct_a_lo", "pct_a_hi"), ci(a))))
                    if level == "instructor_course":
                        mg, ma = mu_gpa[r.course_id], mu_pa[r.course_id]
                        w_g, w_a = n / (n + k_gpa), n / (n + k_pa)
                        sg = lambda x: w_g * x + (1 - w_g) * mg  # noqa: E731
                        sa = lambda x: w_a * x + (1 - w_a) * ma  # noqa: E731
                        d.update(gpa_shrunk=sg(r.gpa), pct_a_shrunk=sa(r.pct_a),
                                 **dict(zip(("gpa_shrunk_lo", "gpa_shrunk_hi"), ci(sg(g)))),
                                 **dict(zip(("pct_a_shrunk_lo", "pct_a_shrunk_hi"), ci(sa(a)))))
                rows.append(d)
        out = pd.DataFrame(rows)
        for col in ("instructor_id",):
            out[col] = out[col].astype("Int64")
        with eng.begin() as cx:
            cx.execute(text("TRUNCATE grade_stats"))
            copy_df(cx, "grade_stats", out[["level", "course_id", "instructor_id", "n_students", "n_quarters",
                "gpa", "gpa_lo", "gpa_hi", "pct_a", "pct_a_lo", "pct_a_hi", "gpa_shrunk", "gpa_shrunk_lo",
                "gpa_shrunk_hi", "pct_a_shrunk", "pct_a_shrunk_lo", "pct_a_shrunk_hi", "hidden"]])
        rec.update(rows=len(out), cells_hidden=int(out.hidden.sum()),
                   course_cells=int((out.level == "course").sum()),
                   instructor_course_cells=int((out.level == "instructor_course").sum()))

        rec["shrinkage_validation"] = validate_shrinkage(gd, k_gpa)
        record("grade_stats", **{k: v for k, v in rec.items()})
        (C.REPORTS / "grades.json").write_text(json.dumps(rec, indent=1, default=float))
        log.info("grade stats: %s", {k: rec[k] for k in ("rows", "cells_hidden", "k_gpa")})
        return rec


def validate_shrinkage(gd: pd.DataFrame, k: float) -> dict:
    """Predict an instructor's GPA in LATER quarters of a course from EARLIER ones: raw mean vs shrunk."""
    def wmean(d):
        n = d.n_letter.sum()
        return (d.avg_gpa * d.n_letter).sum() / n if n else np.nan, n
    errs_raw, errs_shr, ws = [], [], []
    for (cid, iid), d in gd[gd.n_letter > 0].groupby(["course_id", "instructor_id"]):
        qs = sorted(d.idx.unique())
        if len(qs) < 2:
            continue
        cut = qs[len(qs) // 2]
        early, late = d[d.idx < cut], d[d.idx >= cut]
        if early.empty or late.empty:
            continue
        # course mean excluding this instructor's late data = course mean over the early period
        ce = gd[(gd.course_id == cid) & (gd.idx < cut) & (gd.n_letter > 0)]
        mu, _ = wmean(ce)
        xe, ne = wmean(early)
        xl, nl = wmean(late)
        shr = (ne * xe + k * mu) / (ne + k)
        errs_raw.append((xe - xl) ** 2)
        errs_shr.append((shr - xl) ** 2)
        ws.append(nl)
    w = np.array(ws)
    return dict(pairs=len(ws), mse_raw=round(float(np.average(errs_raw, weights=w)), 4),
                mse_shrunk=round(float(np.average(errs_shr, weights=w)), 4),
                shrinkage_improves=bool(np.average(errs_shr, weights=w) < np.average(errs_raw, weights=w)))


if __name__ == "__main__":
    run()
