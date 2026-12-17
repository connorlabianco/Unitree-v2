"""How an instructor's average grades compare with other instructors of the same course, and whether the gap lasts.

    python scripts/instructor_grades.py      # writes reports/instructor_grades.json and site/data/instructors.json

Grades come from the public Daily Nexus records. Campus-wide grade drift is removed first. The gap is shrunk toward zero, and the
shrinkage and the range are set on 2010-2019 data only, then tested on 2022 onward. The gap describes past grading and who
enrolled. It says nothing about teaching quality. Pairs with little data are left out."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from unitree import config as C  # noqa: E402
from unitree.ids import QNUM, normalize_padded  # noqa: E402

MIN_STUDENTS, MIN_QUARTERS, MIN_OTHERS, LATER = 50, 2, 50, 30


def load() -> pd.DataFrame:
    g = pd.read_csv(C.RAW / "courseGrades.csv")
    g = g[(g.nLetterStudents >= 5) & g.avgGPA.notna() & g.instructor.notna()]
    g = g.assign(id=g.course.map(normalize_padded), who=g.instructor.str.strip(), w=g.nLetterStudents, p=g.avgGPA * g.nLetterStudents,
                 t=g.year * 10 + g.quarter.str.strip().str.title().map(QNUM))
    x = g.groupby(["id", "who", "t"], as_index=False)[["w", "p"]].sum()
    return x.assign(y=x.p / x.w)


def gaps(x: pd.DataFrame, min_n: int, min_k: int, min_other: int) -> tuple[pd.DataFrame, float]:
    """Gap between each instructor and the others in a course, and the quarter-to-quarter variance of one instructor's class means."""
    campus = x.groupby("t").p.sum() / x.groupby("t").w.sum()
    z = x.assign(r=x.y - x.t.map(campus))
    z["rw"] = z.r * z.w
    e = z.groupby(["id", "who"]).agg(n=("w", "sum"), k=("t", "nunique"), last=("t", "max"), rw=("rw", "sum")).reset_index()
    e["m"] = e.rw / e.n
    c = e.groupby("id").agg(N=("n", "sum"), S=("rw", "sum"), people=("who", "nunique"))
    e = e.join(c, on="id")
    v = z.merge(e[["id", "who", "m", "k"]], on=["id", "who"]).query("k >= 2")
    s2 = float(((v.r - v.m) ** 2).sum() / (len(v) - v.groupby(["id", "who"]).ngroups))
    e = e[(e.people >= 2) & (e.n >= min_n) & (e.k >= min_k) & (e.N - e.n >= min_other)].copy()
    e["gap"] = e.m - (e.S - e.rw) / (e.N - e.n)
    return e, s2


def paired(x, early, late):
    a, s2 = gaps(x[x.t.between(*early)], MIN_STUDENTS, MIN_QUARTERS, MIN_OTHERS)
    b, _ = gaps(x[x.t.between(*late)], LATER, 1, LATER)
    return a, s2, a.merge(b[["id", "who", "gap", "n"]], on=["id", "who"], suffixes=("", "_later"))


def few(k):
    return np.where(k <= 3, "2-3", np.where(k <= 6, "4-6", "7+"))


def main() -> None:
    x = load()
    _, _, cal = paired(x, (20100, 20145), (20151, 20195))
    slope, width = {}, {}
    for b in ("2-3", "4-6", "7+"):                                    # more quarters taught: less shrinkage, narrower range
        s = cal[few(cal.k) == b]
        slope[b] = float((s.gap * s.gap_later).sum() / (s.gap ** 2).sum())
        width[b] = float(np.quantile((s.gap_later - slope[b] * s.gap).abs(), 0.8))
    est = lambda d: d.gap * pd.Series(few(d.k), index=d.index).map(slope)  # noqa: E731
    half = lambda d: pd.Series(few(d.k), index=d.index).map(width)  # noqa: E731

    _, _, test = paired(x, (20151, 20215), (20221, 99999))
    test = test.assign(est=est(test), half=half(test))
    err = lambda d, p: float(((d.gap_later - p) ** 2).mean())  # noqa: E731
    rng, rows = np.random.default_rng(0), test.reset_index(drop=True)
    by = [np.asarray(v) for v in rows.groupby("id").groups.values()]
    boot = []
    for _ in range(2000):
        b = rows.loc[np.concatenate([by[i] for i in rng.integers(0, len(by), len(by))])]
        boot.append((np.corrcoef(b.gap, b.gap_later)[0, 1], err(b, b.est) - err(b, 0)))
    ci = np.percentile(boot, [2.5, 97.5], axis=0)
    strong = test[test.est.abs() >= 0.1]
    report = dict(calibrated_on="Winter 2010 to Fall 2019", tested_on="gaps from 2015 to 2021 against 2022 onward", shrink=slope, range80_half_width=width,
                  test=dict(pairs=len(test), courses=int(test.id.nunique()), correlation=float(np.corrcoef(test.gap, test.gap_later)[0, 1]), correlation_ci95=ci[:, 0].tolist(),
                            mse_no_difference=err(test, 0), mse_shrunk_gap=err(test, test.est), mse_change=err(test, test.est) - err(test, 0), mse_change_ci95=ci[:, 1].tolist(),
                            range80_coverage=float(((test.gap_later - test.est).abs() <= test.half).mean()),
                            same_direction=dict(min_gap=0.1, pairs=len(strong), share=float((np.sign(strong.est) == np.sign(strong.gap_later)).mean()))),
                  limits=dict(min_students=MIN_STUDENTS, min_quarters=MIN_QUARTERS, min_other_students=MIN_OTHERS))

    now, _ = gaps(x[x.t >= 20160], MIN_STUDENTS, MIN_QUARTERS, MIN_OTHERS)
    now = now[now["last"] >= 20221].assign(est=lambda d: est(d), half=lambda d: half(d))
    out: dict = {}
    for r in now.sort_values(["id", "who"]).itertuples():
        out.setdefault(r.id, []).append([r.who, round(r.est, 2), round(r.half, 2), int(r.n), int(r.k), str(r.last)])
    report["published"] = dict(pairs=len(now), courses=len(out), since=2016, taught_since=2022)
    (C.REPORTS / "instructor_grades.json").write_text(json.dumps(report, indent=1))
    (ROOT / "site" / "data" / "instructors.json").write_text(json.dumps(out, separators=(",", ":")))
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
