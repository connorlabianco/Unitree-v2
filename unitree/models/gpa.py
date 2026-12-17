"""Forecast a course's mean GPA in a future quarter, and test whether forecast-based CHOICES beat random choices.

What is predicted: the enrollment-weighted mean GPA of letter-graded students in a course in a target quarter t,
from grade history that ends at a cutoff quarter c = t - h (h = 1 or 4 quarters ahead). Nothing after c is used:
features, hyperparameter choice, model fitting (training targets are restricted to t' <= first_target - h) and
interval calibration all respect that. No student-level data exists, so this is a COURSE-level average, not a
prediction for an individual student.

Predictors compared (all on the same targets):
  last_offering   the course's most recent quarterly mean
  subject_mean    mean of the course's subject x level band over the last 12 quarters (no course information)
  course_mean     enrollment-weighted mean of all history
  shrunk          empirical-Bayes style: recency-decayed course mean shrunk toward the subject/level prior;
                  half-life and shrinkage strength chosen on the validation window
  model           HistGradientBoostingRegressor on history features (incl. the shrunk estimates)
The shipped predictor is whichever of {shrunk, model} has the lower validation error; the test window only reports.

Time splits: test = the 4 most recent observed grade quarters, validation = the 4 before, training = earlier targets.
Metrics: enrollment-weighted MAE / RMSE; paired bootstrap CI over courses for the MAE difference;
split-conformal 80% / 90% intervals (calibrated on validation residuals by expected class size) and their test coverage.

Selection test (the planner's real question): given interchangeable courses that all ran in a quarter, does choosing by
forecast give a higher REALIZED GPA than choosing at random? Pools are (a) subject x level band and (b) the actual
'choose' requirement pools of majors. Gain = realized mean of the chosen courses minus the mean of the pool (the expected
value of a random choice); capture = gain / gain of the best possible choice (the oracle).
Run: python -m unitree.models.gpa
"""
from __future__ import annotations

import json
from collections import defaultdict

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sqlalchemy import create_engine, text

from .. import config as C
from ..ids import index_to_code, split_id
from ..logutil import log, record, stage

HORIZONS = (1, 4)
MIN_TARGET_N = 10          # a target course-quarter needs at least this many letter-graded students
MIN_HIST_N = 5
HALF_LIVES = (4.0, 8.0, 16.0, 1e9)
KS = (10.0, 30.0, 100.0, 300.0)   # shrinkage strength, in students
PRIOR_WINDOW = 12
SEL_K = 3                  # courses chosen from each subject x level pool
N_BUCKETS = (0, 20, 50, 100, 10 ** 9)
BOOT = 1000
SEED = 20260101
POINTS = {"ap": 4.0, "a": 4.0, "am": 3.7, "bp": 3.3, "b": 3.0, "bm": 2.7, "cp": 2.3, "c": 2.0,
          "cm": 1.7, "dp": 1.3, "d": 1.0, "dm": 0.7, "f": 0.0}


def load_obs(eng) -> pd.DataFrame:
    """course x quarter: n letter-graded students and their mean GPA (instructors pooled), from grade COUNTS."""
    cols = ", ".join(f"coalesce(sum({c}),0) as {c}" for c in POINTS)
    with eng.connect() as cx:
        df = pd.read_sql(text(f"""select g.course_id, q.idx as qidx, {cols} from grade_distributions g
                                  join quarters q using (quarter_code) group by 1, 2"""), cx)
        lv = pd.read_sql(text("select course_id, level_band from courses"), cx)
    counts = df[list(POINTS)].to_numpy(dtype=float)
    n = counts.sum(1)
    df = df.assign(n=n, mean=np.where(n > 0, counts @ np.array(list(POINTS.values())) / np.maximum(n, 1), np.nan))
    df = df[df.n >= 1][["course_id", "qidx", "n", "mean"]].merge(lv, on="course_id", how="left")
    df["level_band"] = df.level_band.fillna("unknown")
    df["subject"] = df.course_id.map(lambda c: split_id(c)[0])
    df["group"] = df.subject + "|" + df.level_band
    return df.sort_values(["course_id", "qidx"]).reset_index(drop=True)


class History:
    """Per-course arrays plus subject-level aggregates; every query takes a cutoff and sees only q <= cutoff."""

    def __init__(self, obs: pd.DataFrame):
        self.obs = obs
        self.by_course = {c: (g.qidx.to_numpy(), g.n.to_numpy(float), g["mean"].to_numpy(float))
                          for c, g in obs.groupby("course_id")}
        self.group_of = obs.drop_duplicates("course_id").set_index("course_id").group.to_dict()
        self.level_of = obs.drop_duplicates("course_id").set_index("course_id").level_band.to_dict()
        agg = obs.assign(wx=obs.n * obs["mean"]).groupby(["group", "qidx"])[["n", "wx"]].sum()
        self._grp: dict[str, dict[int, tuple[float, float]]] = defaultdict(dict)
        for (g, q), r in agg.iterrows():
            self._grp[g][int(q)] = (float(r.n), float(r.wx))
        allq = obs.assign(wx=obs.n * obs["mean"]).groupby("qidx")[["n", "wx"]].sum()
        self._all = {int(q): (float(r.n), float(r.wx)) for q, r in allq.iterrows()}

    def _window(self, table: dict, cutoff: int) -> float | None:
        s = sx = 0.0
        for q in range(cutoff - PRIOR_WINDOW + 1, cutoff + 1):
            if q in table:
                s, sx = s + table[q][0], sx + table[q][1]
        return sx / s if s > 0 else None

    def prior(self, course: str, cutoff: int) -> tuple[float, float]:
        """(subject x level mean, global mean) over the 12 quarters ending at cutoff."""
        gm = self._window(self._all, cutoff)
        sm = self._window(self._grp.get(self.group_of.get(course, ""), {}), cutoff)
        return (sm if sm is not None else gm), gm

    def features(self, course: str, cutoff: int, target_q: int) -> dict | None:
        """Features for `course` using only quarters <= cutoff; None if the course has no history yet."""
        q, n, m = self.by_course[course]
        k = int(np.searchsorted(q, cutoff, side="right"))
        if k == 0:
            return None
        q, n, m = q[:k], n[:k], m[:k]
        age = (cutoff - q).astype(float)
        sub, glob = self.prior(course, cutoff)
        f = dict(n_obs=float(k), tot_n=float(n.sum()), last_mean=float(m[-1]), last_n=float(n[-1]), since_last=float(age[-1]),
                 mean_n=float(n[-8:].mean()), course_mean=float((n * m).sum() / n.sum()), sub_mean=float(sub), glob_mean=float(glob),
                 tq=float(target_q), upper={"lower": 0, "upper": 1, "grad": 2}.get(self.level_of.get(course), 3))
        mu = f["course_mean"]
        f["sd_q"] = float(np.sqrt(np.average((m - mu) ** 2, weights=n))) if k > 1 else np.nan
        recent, older = age < 4, (age >= 4) & (age < 12)
        f["trend"] = (float(np.average(m[recent], weights=n[recent])) - float(np.average(m[older], weights=n[older]))
                      if recent.any() and older.any() else np.nan)
        for hl in HALF_LIVES:
            w = n * 0.5 ** (age / hl)
            W = w.sum()
            xb = float((w * m).sum() / W)
            f[f"ewm_{hl:g}"] = xb
            for kk in KS:
                f[f"sh_{hl:g}_{kk:g}"] = (W * xb + kk * sub) / (W + kk)
        return f


def make_frame(H: History, targets: pd.DataFrame, h: int) -> pd.DataFrame:
    """One row per target course-quarter with features at cutoff = target - h (rows without history are dropped)."""
    rows = []
    for r in targets.itertuples():
        f = H.features(r.course_id, int(r.qidx) - h, (int(r.qidx) % 4) + 1)
        if f is not None:
            f.update(course_id=r.course_id, qidx=int(r.qidx), y=float(r.mean), w=float(r.n), group=H.group_of[r.course_id])
            rows.append(f)
    return pd.DataFrame(rows)


def wmae(y, p, w):
    return float(np.sum(w * np.abs(y - p)) / np.sum(w))


def wrmse(y, p, w):
    return float(np.sqrt(np.sum(w * (y - p) ** 2) / np.sum(w)))


def boot_diff(df: pd.DataFrame, pa: str, pb: str, rng, B=BOOT) -> list[float]:
    """Paired bootstrap (resampling COURSES) CI of weighted MAE(pa) - MAE(pb); negative = pa better."""
    df = df.assign(ea=df.w * (df.y - df[pa]).abs(), eb=df.w * (df.y - df[pb]).abs())
    g = df.groupby("course_id")[["ea", "eb", "w"]].sum()
    a = g.to_numpy()
    out = []
    for _ in range(B):
        t = a[rng.integers(0, len(a), len(a))].sum(0)
        out.append(t[0] / t[2] - t[1] / t[2])
    return [round(float(x), 4) for x in np.percentile(out, [2.5, 97.5])]


def feature_cols(df: pd.DataFrame) -> list[str]:
    skip = {"course_id", "qidx", "y", "w", "group"}
    return [c for c in df.columns if c not in skip and not c.startswith("pred_")]


def fit_model(train: pd.DataFrame):
    m = HistGradientBoostingRegressor(max_iter=250, learning_rate=0.05, max_leaf_nodes=15, min_samples_leaf=40,
                                      l2_regularization=1.0, random_state=0)
    cols = feature_cols(train)
    m.fit(train[cols], train.y, sample_weight=np.sqrt(train.w))
    return m, cols


def best_shrunk(val: pd.DataFrame) -> str:
    cols = [f"sh_{hl:g}_{k:g}" for hl in HALF_LIVES for k in KS]
    return min(cols, key=lambda c: wmae(val.y.values, val[c].values, val.w.values))


def size_bucket(mean_n: np.ndarray) -> np.ndarray:
    return np.digitize(mean_n, N_BUCKETS[1:-1])


def conformal(val: pd.DataFrame, pred: str) -> dict:
    """|residual| quantiles by expected class size, from validation only."""
    res = (val.y - val[pred]).abs().values
    b = size_bucket(val.mean_n.values)
    out = {}
    for lvl in (0.8, 0.9):
        out[lvl] = {int(k): float(np.quantile(res[b == k], lvl)) if (b == k).sum() >= 20 else float(np.quantile(res, lvl))
                    for k in range(len(N_BUCKETS) - 1)}
    return out


def coverage(df: pd.DataFrame, pred: str, cq: dict) -> dict:
    b = size_bucket(df.mean_n.values)
    res = (df.y - df[pred]).abs().values
    return {f"{int(lvl * 100)}": round(float(np.mean(res <= np.array([cq[lvl][int(k)] for k in b]))), 3) for lvl in (0.8, 0.9)}


def choose_pools(eng) -> list[tuple[frozenset, int]]:
    from ..planner.plan import load_data
    d = load_data(eng)
    seen: dict[tuple, int] = {}

    def walk(t):
        if t["type"] == "choose":
            k = int(max(1, round(t["n"] / 4))) if t["unit"] == "credits" else int(t["n"])
            seen[(frozenset(t["pool"]), k)] = 1
        for ch in t.get("items", []) + t.get("options", []):
            walk(ch)
    for m in d.majors.values():
        walk(m["tree"])
    return list(seen)


def selection_cells(test: pd.DataFrame, pools: list[tuple[frozenset, int]], preds: list[str]) -> pd.DataFrame:
    """One row per (pool, quarter) with enough candidates: realized gain of each method over a random pick."""
    rows = []
    jit = np.random.default_rng(SEED + 1)  # ties are broken at random (expected gain 0), never by row order
    by_q = {q: g.set_index("course_id") for q, g in test.groupby("qidx")}
    for pid, (pool, k) in enumerate(pools):
        for q, g in by_q.items():
            cand = g[g.index.isin(pool)]
            if len(cand) < k + 2:
                continue
            cand = cand.assign(**{p: cand[p] + jit.normal(0, 1e-9, len(cand)) for p in preds})
            base = float(cand.y.mean())
            orc = float(cand.y.nlargest(k).mean()) - base
            row = dict(pool=pid, qidx=q, size=len(cand), k=k, oracle_gain=orc)
            for p in preds:
                top = cand.nlargest(k, p)
                row[f"gain_{p}"] = float(top.y.mean()) - base
                row[f"curse_{p}"] = float(top[p].mean() - top.y.mean())
            rows.append(row)
    return pd.DataFrame(rows)


def summarize_cells(cells: pd.DataFrame, preds: list[str], rng) -> dict:
    out = {"n_cells": int(len(cells)), "n_pools": int(cells.pool.nunique()), "mean_pool_size": round(float(cells["size"].mean()), 1),
           "mean_oracle_gain": round(float(cells.oracle_gain.mean()), 4)}
    pools = {p: g for p, g in cells.groupby("pool")}
    keys = list(pools)
    for p in preds:
        g = cells[f"gain_{p}"]
        boots = []
        for _ in range(BOOT):
            samp = pd.concat([pools[keys[i]] for i in rng.integers(0, len(keys), len(keys))])
            boots.append(samp[f"gain_{p}"].mean())
        out[p] = dict(mean_gain=round(float(g.mean()), 4), ci95=[round(float(x), 4) for x in np.percentile(boots, [2.5, 97.5])],
                      capture_of_oracle=round(float(g.sum() / cells.oracle_gain.sum()), 3),
                      predicted_minus_realized_of_chosen=round(float(cells[f"curse_{p}"].mean()), 4))
    if "model" in preds and "shrunk" in preds:  # paired comparison over the same pools (separate rng: other numbers unchanged)
        prng = np.random.default_rng(SEED + 7)
        d = {p: (g["gain_model"] - g["gain_shrunk"]) for p, g in pools.items()}
        boots = [pd.concat([d[keys[i]] for i in prng.integers(0, len(keys), len(keys))]).mean() for _ in range(BOOT)]
        out["model_minus_shrunk"] = dict(mean_gain_diff=round(float(pd.concat(list(d.values())).mean()), 4),
                                         ci95=[round(float(x), 4) for x in np.percentile(boots, [2.5, 97.5])])
    return out


@stage("gpa_forecast")
def run() -> dict:
    eng = create_engine(C.DATABASE_URL)
    rng = np.random.default_rng(SEED)
    obs = load_obs(eng)
    H = History(obs)
    qs = sorted(obs.qidx.unique())
    test_q, val_q = qs[-4:], qs[-8:-4]
    tgt = obs[obs.n >= MIN_TARGET_N]
    rep: dict = dict(
        windows=dict(test=[index_to_code(q) for q in test_q], validation=[index_to_code(q) for q in val_q],
                     train_targets_through=index_to_code(val_q[0] - 1)),
        definition="enrollment-weighted mean GPA of a course in a quarter, from history ending h quarters earlier; course-level, not per student",
        n_courses=int(obs.course_id.nunique()), n_course_quarters=int(len(obs)), horizons={})
    pools_choose = choose_pools(eng)
    pools_subj = [(frozenset(g.course_id), SEL_K) for _, g in tgt.groupby("group") if g.course_id.nunique() >= SEL_K + 3]
    served: dict[int, dict] = {}
    for h in HORIZONS:
        # strict: every training label must be known at the earliest cutoff used to predict the first evaluated quarter
        tr_t = tgt[tgt.qidx <= val_q[0] - h]
        va_t, te_t = tgt[tgt.qidx.isin(val_q)], tgt[tgt.qidx.isin(test_q)]
        tr, va, te = (make_frame(H, x, h) for x in (tr_t, va_t, te_t))
        tr = tr[tr.qidx >= 2011 * 4]
        sh = best_shrunk(va)
        for df in (va, te):
            df["pred_last_offering"], df["pred_subject_mean"], df["pred_course_mean"] = df.last_mean, df.sub_mean, df.course_mean
            df["pred_shrunk"] = df[sh]
        model, cols = fit_model(tr)
        va["pred_model"] = model.predict(va[cols])
        errs_val = {p: wmae(va.y.values, va[f"pred_{p}"].values, va.w.values) for p in ("last_offering", "subject_mean", "course_mean", "shrunk", "model")}
        chosen = "model" if errs_val["model"] < errs_val["shrunk"] else "shrunk"
        # test: refit on all targets whose labels were known before the first test cutoff
        tr2_t = tgt[tgt.qidx <= test_q[0] - h]
        tr2 = make_frame(H, tr2_t, h)
        tr2 = tr2[tr2.qidx >= 2011 * 4]
        model2, cols2 = fit_model(tr2)
        te["pred_model"] = model2.predict(te[cols2])
        te["pred_chosen"] = te[f"pred_{chosen}"]
        va["pred_chosen"] = va[f"pred_{chosen}"]
        methods = ["last_offering", "subject_mean", "course_mean", "shrunk", "model"]
        res = {p: dict(mae=round(wmae(te.y.values, te[f"pred_{p}"].values, te.w.values), 4),
                       rmse=round(wrmse(te.y.values, te[f"pred_{p}"].values, te.w.values), 4)) for p in methods}
        best_base = min(("last_offering", "subject_mean", "course_mean", "shrunk"), key=lambda p: errs_val[p])
        cq = conformal(va, "pred_chosen")
        te = te.rename(columns={f"pred_{p}": p for p in methods})
        va = va.rename(columns={f"pred_{p}": p for p in methods})
        diff = boot_diff(te, "model", best_base, rng)
        sel = {}
        # subject_mean carries no within-subject information, so it is only meaningful for pools that span subjects
        for name, pools, ps in (("requirement_pools", pools_choose, ["model", "shrunk", "last_offering", "subject_mean"]),
                                ("subject_level_pools", pools_subj, ["model", "shrunk", "last_offering"])):
            cells = selection_cells(te.assign(), pools, ps)
            if len(cells):
                sel[name] = summarize_cells(cells, ps, rng)
        rep["horizons"][str(h)] = dict(
            n_train=int(len(tr)), n_validation=int(len(va)), n_test=int(len(te)), n_test_courses=int(te.course_id.nunique()),
            test_weighted_target_sd=round(float(np.sqrt(np.cov(te.y, aweights=te.w))), 4),
            validation_mae={k: round(v, 4) for k, v in errs_val.items()}, shrunk_setting=sh, chosen=chosen, best_baseline=best_base,
            test=res, model_minus_best_baseline_mae_ci95=diff,
            interval_coverage_test={"nominal": "80% / 90%", **coverage(te.assign(pred_chosen=te[chosen]), "pred_chosen", cq)},
            interval_halfwidth_by_size={f"{lvl}": cq[lvl] for lvl in cq}, selection=sel)
        served[h] = dict(chosen=chosen, shrunk=sh, cq=cq)
        log.info("gpa h=%d chosen=%s test MAE %s ; model-best_baseline CI %s", h, chosen, {k: v["mae"] for k, v in res.items()}, diff)
    rep["caveats"] = [
        "Course-level averages from aggregated grade counts; no student-level data, so nothing here predicts an individual's GPA.",
        "A course's mean GPA reflects both grading and who enrolls; it is not a measure of difficulty or workload.",
        "Pools are proxies for interchangeable choices: courses in the same pool ran in the same quarter but differ in content.",
        "Daily Nexus data only includes classes with at least 5 letter-graded students; targets need at least 10."]
    last = qs[-1]
    h = 4
    tr_all = make_frame(H, tgt[tgt.qidx <= last - h], h)
    tr_all = tr_all[tr_all.qidx >= 2011 * 4]
    smodel, scols = fit_model(tr_all)
    sh = served[h]["shrunk"]
    cq = served[h]["cq"]
    out = []
    for c in obs[obs.qidx > last - PRIOR_WINDOW].course_id.unique():
        preds = []
        for tq in (1, 2, 3, 4):
            f = H.features(c, last, tq)
            if f is None:
                continue
            fr = pd.DataFrame([f])
            preds.append(float(smodel.predict(fr[scols])[0]) if served[h]["chosen"] == "model" else f[sh])
        if not preds:
            continue
        f = H.features(c, last, 1)
        b = int(size_bucket(np.array([f["mean_n"]]))[0])
        e = float(np.mean(preds))
        out.append(dict(course_id=c, expected_gpa=round(min(4.0, e), 3), lo80=round(max(0.0, e - cq[0.8][b]), 3), hi80=round(min(4.0, e + cq[0.8][b]), 3),
                        lo90=round(max(0.0, e - cq[0.9][b]), 3), hi90=round(min(4.0, e + cq[0.9][b]), 3),
                        mean_class_size=round(f["mean_n"], 1), last_graded_quarter=index_to_code(int(last - f["since_last"])), method=served[h]["chosen"]))
    fc = pd.DataFrame(out)
    with eng.begin() as cx:
        cx.execute(text("DROP TABLE IF EXISTS gpa_forecasts"))
        cx.execute(text("""CREATE TABLE gpa_forecasts (course_id TEXT PRIMARY KEY, expected_gpa NUMERIC, lo80 NUMERIC, hi80 NUMERIC,
                           lo90 NUMERIC, hi90 NUMERIC, mean_class_size NUMERIC, last_graded_quarter TEXT, method TEXT)"""))
        from ..etl.load import copy_df
        copy_df(cx, "gpa_forecasts", fc)
    rep["forecasts_written"] = int(len(fc))
    rep["forecast_method"] = served[h]["chosen"]
    (C.REPORTS / "gpa_forecast.json").write_text(json.dumps(rep, indent=1))
    record("gpa_forecast", forecasts=len(fc), method=served[h]["chosen"])
    return rep


if __name__ == "__main__":
    r = run()
    for h, v in r["horizons"].items():
        print("h =", h, "| chosen:", v["chosen"], "| best baseline:", v["best_baseline"])
        print("  test MAE:", {k: x["mae"] for k, x in v["test"].items()}, "| target sd", v["test_weighted_target_sd"])
        print("  model - best baseline MAE CI95:", v["model_minus_best_baseline_mae_ci95"], "| coverage:", v["interval_coverage_test"])
        for name, s in v["selection"].items():
            print("  ", name, {k: s[k] for k in ("n_cells", "n_pools", "mean_pool_size", "mean_oracle_gain")})
            for p in ("model", "shrunk", "last_offering", "subject_mean"):
                if p in s:
                    print("     ", p, s[p])
