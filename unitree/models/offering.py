"""Predict whether a course is offered in a future quarter, as a calibrated probability.

Design (rolling origin, no random split, no look-ahead):
  * Quarter code = year*10+q (1 Winter, 2 Spring, 3 Summer, 4 Fall); internally a contiguous quarter index.
  * Labels: GRADES ONLY by default (``Panel(eng, label_source='grades')``). The UCSB API schedules only exist from
    20242 on, so mixing them in shifts the label source mid-series; ``label_source='union'`` is kept only as a
    secondary check (``run('union')``), never shipped.
  * A prediction is made at a cutoff T (= last observed quarter) for target t = T+h, h = 1..12. Population: courses
    with a grade-offering in the 16 quarters ending at T. Every feature is computed from columns <= T only
    (``Panel.features`` slices the matrices at T before touching them; ``tests/test_offering.py`` scrambles the
    post-cutoff columns and checks the features do not move).
  * Backtest cutoffs: every Winter and Fall 2013-2024. One model per cutoff year is fit (at the Winter cutoff, using
    only rows whose target is already observed then) and used for that year's Winter and Fall cutoffs.
  * Validation targets: 2014-2018. Test targets: 2019 up to the last graded quarter. Calibrators (Platt for the
    logistic regression, isotonic for gradient boosting) are fit on validation rows only; the validation log loss
    used for the ship decision is out-of-fold (course-grouped) so it is not flattered by in-sample calibration.
  * Baselines are probabilities: Laplace-smoothed same-quarter frequency (k+1)/(n+2) over the last n same-quarter
    occurrences observed at or before T (n tuned on validation), same-quarter-last-year (n=1) and freq_3y (n=3).
  * Ship rule (validation only): ship the best learned model iff its validation log loss beats the best baseline;
    otherwise ship the Laplace frequency as a probability. The test interval is reported, never used to choose.
"""
from __future__ import annotations

import gc
import json
import os
import sys
import time
import warnings

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sqlalchemy import create_engine, text

from .. import config as C
from ..ids import index_to_code, level_of, quarter_index
from ..logutil import log, record, stage

HORIZONS = tuple(range(1, 13))
LOOKBACK = 16  # population window and the horizon of the "recent" features, in quarters
BASE_NS = (1, 2, 3, 4, 5, 6, 8)  # same-quarter windows for the Laplace baselines
BACKTEST_YEARS = tuple(range(2013, 2025))
VAL_FIRST, VAL_LAST = "20141", "20184"
TEST_FIRST = "20191"
MAX_TRAIN_ROWS = 1_500_000  # training rows are subsampled (fixed seed) above this
EPS = 1e-3  # probabilities are clipped to [EPS, 1-EPS] before any log loss (fixed a priori)
N_BOOT = 1000
FEATS = ["h", "years_ahead", "q", "sq1", "sq2", "sq3", "sq4", "freq_sameq_3y", "freq_sameq_6", "freq_sameq_all", "n_sq",
         "freq_any_4q", "freq_any_8q", "freq_any_16q", "since_last", "years_active", "n_off", "level", "upper", "grad",
         "enr_mean8", "enr_trend", "enr_last", "instr_n12", "instr_active", "last_instr_active", "instr_sameq",
         "subject_code_id"]
INSTR_FEATS = ["instr_n12", "instr_active", "last_instr_active", "instr_sameq"]


class Panel:
    """Course x quarter matrices built once: offered[c,t], mean enrollment[c,t] and instructor records."""

    def __init__(self, eng, label_source: str = "grades"):
        if label_source not in ("grades", "union"):
            raise ValueError(label_source)
        with eng.connect() as cx:
            off = pd.read_sql(text("""select o.course_id, q.idx, o.in_grades, o.in_api from course_offerings o
                                      join quarters q using (quarter_code)"""), cx)
            self.last_graded_idx = int(off.idx[off.in_grades].max())
            if label_source == "grades":
                off = off[off.in_grades]
            enr = pd.read_sql(text("""select g.course_id, q.idx, sum(g.n_letter) n from grade_distributions g
                                      join quarters q using (quarter_code) group by 1,2"""), cx)
            ins = pd.read_sql(text("""select distinct g.course_id, q.idx, g.instructor_id from grade_distributions g
                                      join quarters q using (quarter_code)"""), cx)
            crs = pd.read_sql(text("select course_id, subject_code, number from courses"), cx)
        self.label_source = label_source
        self.idx0, self.idx1 = int(off.idx.min()), int(off.idx.max())
        self.courses = sorted(off.course_id.unique())
        ci = {c: i for i, c in enumerate(self.courses)}
        T = self.idx1 - self.idx0 + 1
        O = np.zeros((len(ci), T), bool)
        O[off.course_id.map(ci).values, off.idx.values - self.idx0] = True
        E = np.full((len(ci), T), np.nan)
        e = enr[enr.course_id.isin(ci) & (enr.idx <= self.idx1)]
        E[e.course_id.map(ci).values, e.idx.values - self.idx0] = e.n.values
        meta = crs.set_index("course_id").loc[self.courses]
        level = np.array([level_of(n) or 0 for n in meta.number])
        subj = meta.subject_code.str.replace(r"\s?W$", "", regex=True)
        subj = subj.where(subj.map(subj.value_counts()) >= 15, "OTHER")
        self.subj_codes = {s: i for i, s in enumerate(sorted(subj.unique()))}
        i2 = ins[ins.course_id.isin(ci) & (ins.idx <= self.idx1)]
        self._setup(O, E, level, subj.map(self.subj_codes).values, i2.course_id.map(ci).values,
                    i2.idx.values - self.idx0, i2.instructor_id.values)
        self.sources = dict(grades=int(off.in_grades.sum()), api=int(off.in_api.sum()))
        self.quarter_counts = {int(k): int(v) for k, v in off.groupby("idx").course_id.nunique().items()}

    @classmethod
    def from_arrays(cls, O, E, level, subj_id, ic, iq, ii, idx0: int = 0, courses=None) -> Panel:
        """Build a panel from raw arrays (used by the leakage test and for synthetic checks)."""
        p = cls.__new__(cls)
        p.idx0, p.idx1 = idx0, idx0 + O.shape[1] - 1
        p.courses = list(courses) if courses is not None else [f"C{i}" for i in range(O.shape[0])]
        p.label_source, p.sources, p.quarter_counts, p.last_graded_idx = "arrays", {}, {}, p.idx1
        p._setup(np.asarray(O, bool).copy(), np.asarray(E, float).copy(), np.asarray(level), np.asarray(subj_id),
                 np.asarray(ic), np.asarray(iq), np.asarray(ii))
        return p

    def _setup(self, O, E, level, subj_id, ic, iq, ii):
        self.O, self.E, self.level, self.subj_id = O, E, level, subj_id
        self.ic, self.iq = ic.astype(int), iq.astype(int)  # instructor records: course row, column, instructor id
        _, self.ii = np.unique(ii, return_inverse=True)
        self.n_instr = int(self.ii.max()) + 1 if len(self.ii) else 0
        self._cache: dict = {}

    def col(self, idx: int) -> int:
        return idx - self.idx0

    def _state(self, cutoff: int) -> dict:
        if cutoff in self._cache:
            return self._cache[cutoff]
        Tc = self.col(cutoff)
        Os, Es = self.O[:, : Tc + 1], self.E[:, : Tc + 1]
        ids = np.where(Os[:, max(0, Tc - LOOKBACK + 1):].any(1))[0]  # grade-offering in the 16 quarters up to cutoff
        Oi, Ei = Os[ids], Es[ids]
        last = Tc - np.argmax(Oi[:, ::-1], axis=1)
        first = np.argmax(Oi, axis=1)
        with np.errstate(all="ignore"), warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)  # all-NaN enrollment rows are expected
            enr_mean8 = np.nanmean(Ei[:, -8:], axis=1)
            a, b = np.nanmean(Ei[:, -4:], axis=1), np.nanmean(Ei[:, -8:-4], axis=1)
            enr_trend = np.where(b > 0, a / b - 1, np.nan)
        s = dict(Tc=Tc, ids=ids, Oi=Oi, last=last,
                 freq_any_4q=Oi[:, -4:].mean(1), freq_any_8q=Oi[:, -8:].mean(1), freq_any_16q=Oi[:, -16:].mean(1),
                 since_last=Tc - last, years_active=(Tc - first) / 4, n_off=Oi.sum(1).astype(float),
                 enr_mean8=enr_mean8, enr_trend=enr_trend, enr_last=Ei[np.arange(len(ids)), last])
        # instructor history, past records only (iq <= cutoff)
        m = self.iq <= Tc
        ic, iq, ii = self.ic[m], self.iq[m], self.ii[m]
        A = np.zeros((self.n_instr, Tc + 1), bool)  # instructor taught anything (graded) in column
        A[ii, iq] = True
        pos = np.full(self.O.shape[0], -1)
        pos[ids] = np.arange(len(ids))
        w = (pos[ic] >= 0) & (iq >= Tc - 11)
        pairs = np.unique(np.stack([pos[ic[w]], ii[w]], 1), axis=0) if w.any() else np.zeros((0, 2), int)
        pc, pi = pairs[:, 0], pairs[:, 1]
        n_pairs = np.bincount(pc, minlength=len(ids)).astype(float)
        with np.errstate(all="ignore"):
            active = A[pi, max(0, Tc - 3): Tc + 1].any(1) if len(pi) else np.zeros(0, bool)
            s["instr_n12"] = n_pairs
            s["instr_active"] = np.bincount(pc, weights=active, minlength=len(ids)) / np.where(n_pairs > 0, n_pairs, np.nan)
            lastcol = np.full(self.O.shape[0], -1)
            lastcol[ids] = last
            wl = (pos[ic] >= 0) & (iq == lastcol[ic])
            lp = np.unique(np.stack([pos[ic[wl]], ii[wl]], 1), axis=0) if wl.any() else np.zeros((0, 2), int)
            ln = np.bincount(lp[:, 0], minlength=len(ids)).astype(float)
            la = A[lp[:, 1], max(0, Tc - 3): Tc + 1].any(1) if len(lp) else np.zeros(0, bool)
            s["last_instr_active"] = np.bincount(lp[:, 0], weights=la, minlength=len(ids)) / np.where(ln > 0, ln, np.nan)
        s.update(A=A, pc=pc, pi=pi, n_pairs=n_pairs)
        self._cache[cutoff] = s
        return s

    def features(self, cutoff: int, h: int) -> pd.DataFrame:
        """Feature rows for target t=cutoff+h for every course in the population at ``cutoff``."""
        s = self._state(cutoff)
        t, Tc, ids, Oi = cutoff + h, s["Tc"], s["ids"], s["Oi"]
        n = len(ids)
        ya = -(-h // 4)  # whole years ahead: the latest same-quarter occurrence at/before the cutoff is t - 4*ya
        j0 = self.col(t) - 4 * ya
        cs = [j0 - 4 * k for k in range(20) if j0 - 4 * k >= 0]
        S = Oi[:, cs].astype(float) if cs else np.zeros((n, 0))
        cum = np.cumsum(S, axis=1)
        nan = np.full(n, np.nan)
        f = dict(h=np.full(n, h, float), years_ahead=np.full(n, ya, float), q=np.full(n, (t % 4) + 1, float))
        for m in range(1, 5):
            f[f"sq{m}"] = S[:, m - 1] if len(cs) >= m else nan
        for name, k in (("freq_sameq_3y", 3), ("freq_sameq_6", 6)):
            kk = min(k, len(cs))
            f[name] = cum[:, kk - 1] / kk if kk else nan
        f["freq_sameq_all"] = cum[:, -1] / len(cs) if cs else nan
        f["n_sq"] = np.full(n, float(len(cs)))
        for k in ("freq_any_4q", "freq_any_8q", "freq_any_16q", "since_last", "years_active", "n_off", "enr_mean8", "enr_trend",
                  "enr_last", "instr_n12", "instr_active", "last_instr_active"):
            f[k] = s[k]
        lv = self.level[ids]
        f["level"], f["upper"], f["grad"] = lv.astype(float), ((lv >= 100) & (lv < 200)).astype(float), (lv >= 200).astype(float)
        if 0 <= j0 <= Tc and len(s["pc"]):
            with np.errstate(all="ignore"):
                f["instr_sameq"] = np.bincount(s["pc"], weights=s["A"][s["pi"], j0], minlength=n) / np.where(s["n_pairs"] > 0, s["n_pairs"], np.nan)
        else:
            f["instr_sameq"] = nan
        f["subject_code_id"] = self.subj_id[ids].astype(float)
        for k in BASE_NS:  # Laplace-smoothed same-quarter frequency over the last k occurrences
            kk = min(k, len(cs))
            f[f"lap{k}"] = (cum[:, kk - 1] + 1) / (kk + 2) if kk else np.full(n, 0.5)
        df = pd.DataFrame(f)
        df["origin"], df["course_idx"], df["target"] = cutoff, ids, t
        df["y"] = Oi_target(self.O, ids, self.col(t))
        return df

    def frame(self, cutoffs, horizons=HORIZONS, max_target=None, labeled_only=False) -> pd.DataFrame:
        parts = []
        for T in cutoffs:
            for h in horizons:
                if max_target is not None and T + h > max_target:
                    continue
                parts.append(_compact(self.features(T, h)))
        df = pd.concat(parts, ignore_index=True)
        return df[df.y >= 0] if labeled_only else df


def _compact(df: pd.DataFrame) -> pd.DataFrame:
    """float32 features / int32 ids: the full training frame has ~4M rows and must fit in memory."""
    for c in df.columns:
        if c in ("y",):
            df[c] = df[c].astype(np.int8)
        elif c in ("origin", "course_idx", "target"):
            df[c] = df[c].astype(np.int32)
        else:
            df[c] = df[c].astype(np.float32)
    return df


def Oi_target(O, ids, col):
    return O[ids, col].astype(np.int8) if col < O.shape[1] else np.full(len(ids), -1, np.int8)


def make_model(name: str):
    if name == "hist_gbm":
        return HistGradientBoostingClassifier(max_iter=150, learning_rate=0.1, max_leaf_nodes=31, min_samples_leaf=100,
                                              l2_regularization=1.0, categorical_features=[FEATS.index("subject_code_id")],
                                              random_state=0)
    return make_pipeline(SimpleImputer(strategy="median", add_indicator=True), StandardScaler(),
                         LogisticRegression(max_iter=300, C=1.0))


def prep(df: pd.DataFrame, name: str) -> np.ndarray:
    X = df[FEATS]
    if name == "hist_gbm":
        return X.values.astype(np.float32)
    X = X.drop(columns=["subject_code_id"]).copy()
    for qq in (1, 2, 3):
        X[f"q{qq}"] = (df.q == qq).astype(float)
    for c in ("sq1", "freq_sameq_3y", "freq_any_8q", "since_last", "instr_active"):
        X[f"ya_x_{c}"] = df.years_ahead * df[c]
    for qq in (1, 2, 3):
        X[f"q{qq}_x_sq1"] = X[f"q{qq}"] * df.sq1
    X["log_level"] = np.log1p(df.level)
    X["log_enr"] = np.log1p(df.enr_mean8)
    return X.values.astype(np.float32)


def logit(p):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p))


class Calibrator:
    """Platt scaling (logistic regression on the logit score) or isotonic regression."""

    def __init__(self, kind: str):
        self.kind = kind

    def fit(self, p, y):
        if self.kind == "platt":
            self.m = LogisticRegression(C=1e4, max_iter=200).fit(logit(p).reshape(-1, 1), y)
        else:
            self.m = IsotonicRegression(y_min=0, y_max=1, out_of_bounds="clip").fit(p, y)
        return self

    def predict(self, p):
        q = self.m.predict_proba(logit(p).reshape(-1, 1))[:, 1] if self.kind == "platt" else self.m.predict(p)
        return np.clip(q, EPS, 1 - EPS)


CAL_KIND = {"logreg": "platt", "hist_gbm": "isotonic"}


def row_loss(y, p):
    p = np.clip(p, EPS, 1 - EPS)
    return -(y * np.log(p) + (1 - y) * np.log1p(-p))


def reliability(y, p, bins=10):
    b = np.minimum((np.clip(p, 0, 1) * bins).astype(int), bins - 1)
    out = []
    for k in range(bins):
        m = b == k
        out.append(dict(lo=k / bins, hi=(k + 1) / bins, n=int(m.sum()),
                        mean_p=float(p[m].mean()) if m.any() else None, frac_pos=float(y[m].mean()) if m.any() else None))
    return out


def metrics(y, p) -> dict:
    y, p = np.asarray(y), np.clip(np.asarray(p, float), EPS, 1 - EPS)
    rel = reliability(y, p)
    ece = sum(r["n"] * abs(r["mean_p"] - r["frac_pos"]) for r in rel if r["n"]) / len(y)
    pred = p >= 0.5
    tp, fp, fn = int((pred & (y == 1)).sum()), int((pred & (y == 0)).sum()), int((~pred & (y == 1)).sum())
    two = len(set(y.tolist())) == 2
    return dict(n=int(len(y)), positive_rate=float(y.mean()), log_loss=float(row_loss(y, p).mean()),
                brier=float(np.mean((p - y) ** 2)), ece=float(ece),
                pr_auc=float(average_precision_score(y, p)) if two else None,
                auc=float(roc_auc_score(y, p)) if two and len(np.unique(p)) > 1 else (0.5 if two else None),
                precision=tp / (tp + fp) if tp + fp else 0.0, recall=tp / (tp + fn) if tp + fn else 0.0,
                f1=2 * tp / (2 * tp + fp + fn) if tp else 0.0, reliability=rel)


def metrics_by_h(y, p, h) -> dict:
    out = {"overall": metrics(y, p)}
    out["by_horizon"] = {int(k): {kk: v for kk, v in metrics(y[h == k], p[h == k]).items() if kk != "reliability"}
                         for k in sorted(set(h.tolist()))}
    return out


def cluster_bootstrap(course, d, b=N_BOOT, seed=0):
    """Paired course-clustered bootstrap of mean(d) (d = per-row loss difference); returns the point value and 95% CI."""
    codes, uniq = pd.factorize(course)
    sd, nn = np.bincount(codes, weights=d), np.bincount(codes).astype(float)
    rng = np.random.default_rng(seed)
    out = np.empty(b)
    for i in range(0, b, 100):
        w = rng.multinomial(len(uniq), np.full(len(uniq), 1 / len(uniq)), size=min(100, b - i)).astype(float)
        out[i:i + len(w)] = (w @ sd) / (w @ nn)
    return dict(diff=float(d.mean()), ci95=[float(np.percentile(out, 2.5)), float(np.percentile(out, 97.5))])


def cluster_bootstrap_f1(course, y, pa, pb, b=N_BOOT, seed=0):
    """CI of F1(a)-F1(b) at the 0.5 threshold, resampling courses (kept for the README script's old key)."""
    codes, uniq = pd.factorize(course)
    def cnt(p):
        pr = p >= 0.5
        return [np.bincount(codes, weights=v.astype(float)) for v in (pr & (y == 1), pr & (y == 0), ~pr & (y == 1))]
    ca, cb = cnt(pa), cnt(pb)
    rng = np.random.default_rng(seed)
    out = []
    for i in range(0, b, 100):
        w = rng.multinomial(len(uniq), np.full(len(uniq), 1 / len(uniq)), size=min(100, b - i)).astype(float)
        f = []
        for tp, fp, fn in (ca, cb):
            a, bb, c = w @ tp, w @ fp, w @ fn
            f.append(2 * a / np.maximum(2 * a + bb + c, 1e-12))
        out.append(f[0] - f[1])
    out = np.concatenate(out)
    return [float(np.percentile(out, 2.5)), float(np.percentile(out, 97.5))]


def _qcode(i: int) -> str:
    return index_to_code(int(i))


def backtest_cutoffs(P: Panel):
    return [quarter_index(f"{y}{q}") for y in BACKTEST_YEARS for q in (1, 4) if quarter_index(f"{y}{q}") <= P.idx1]


def fit_predict(P: Panel, full: pd.DataFrame, fit_cut: int, pred_cutoffs) -> tuple[pd.DataFrame, dict]:
    """Fit both models on rows labelled by ``fit_cut`` and score every row whose origin is in pred_cutoffs."""
    tr = full.loc[(full.origin <= fit_cut) & (full.target <= fit_cut) & (full.y >= 0), FEATS + ["y"]]
    n_avail = len(tr)
    if len(tr) > MAX_TRAIN_ROWS:
        tr = tr.sample(MAX_TRAIN_ROWS, random_state=0)
    te = full[full.origin.isin(list(pred_cutoffs))].copy()
    times = {}
    for name in ("logreg", "hist_gbm"):
        t0 = time.perf_counter()
        Xtr, Xte = prep(tr, name), prep(te, name)
        dead = np.isnan(Xtr).all(0)  # a column with no observed value yet (earliest fits) breaks the GBM binner
        Xtr[:, dead], Xte[:, dead] = 0.0, 0.0
        m = make_model(name).fit(Xtr, tr.y.values)
        te[f"raw_{name}"] = m.predict_proba(Xte)[:, 1]
        times[name] = time.perf_counter() - t0
        del Xtr, Xte, m
    te = te[["origin", "course_idx", "target", "y", "h"] + [f"lap{k}" for k in BASE_NS] + [f"raw_{n}" for n in ("logreg", "hist_gbm")]]
    times["train_rows"], times["train_rows_used"] = int(n_avail), int(len(tr))
    del tr
    gc.collect()
    return te, times


def oof_calibrate(p, y, groups, kind, k=5):
    out = np.empty(len(p))
    for a, b in GroupKFold(k).split(p, y, groups):
        out[b] = Calibrator(kind).fit(p[a], y[a]).predict(p[b])
    return out


def evaluate_all(P: Panel, full: pd.DataFrame) -> dict:
    """Run the rolling-origin backtest and the serving fit; returns every table needed for reporting/writing."""
    cuts = backtest_cutoffs(P)
    parts, fit_times = [], {}
    ck = os.environ.get("UNITREE_OFFERING_CKPT")  # optional dev cache of raw predictions (same code/data only)
    if ck:
        os.makedirs(ck, exist_ok=True)

    def cached(tag, fit_cut, pcs):
        f = f"{ck}/{P.label_source}_{tag}.pkl" if ck else None
        if f and os.path.exists(f):
            return pd.read_pickle(f)
        r = fit_predict(P, full, fit_cut, pcs)
        if f:
            pd.to_pickle(r, f)
        return r

    for y in BACKTEST_YEARS:
        fit_cut = quarter_index(f"{y}1")
        te, tm = cached(y, fit_cut, [c for c in cuts if c // 4 == y])
        parts.append(te)
        fit_times[y] = tm
        log.info("offering fit %s: %s", y, {k: round(v, 1) if isinstance(v, float) else v for k, v in tm.items()})
    bt = pd.concat(parts, ignore_index=True)
    serve, tm = cached('serving', P.idx1, [P.idx1])
    fit_times["serving"] = tm
    return dict(bt=bt, serve=serve, fit_times=fit_times, cuts=cuts)


def run(label_source: str = "grades") -> dict:
    t_start = time.perf_counter()
    eng = create_engine(C.DATABASE_URL)
    primary = label_source == "grades"
    with stage("offering_model" if primary else "offering_model_union_check"):
        P = Panel(eng, label_source)
        last_eval = P.last_graded_idx  # test targets stop at the last graded quarter in both label modes
        origins = range(P.idx0 + 8, P.idx1 + 1)
        full = P.frame(origins)
        log.info("offering frame: %d rows (%s labels)", len(full), label_source)
        R = evaluate_all(P, full)
        bt, serve = R["bt"], R["serve"]
        bt = bt[(bt.target <= last_eval)].copy()
        tcode = (bt.target // 4 * 10 + bt.target % 4 + 1)
        val_m = ((tcode >= int(VAL_FIRST)) & (tcode <= int(VAL_LAST))).values & (bt.y >= 0).values
        test_m = (tcode >= int(TEST_FIRST)).values & (bt.y >= 0).values
        V, Te = bt[val_m].copy(), bt[test_m].copy()
        yv, yt = V.y.values.astype(int), Te.y.values.astype(int)

        nloss = {k: float(row_loss(yv, V[f"lap{k}"].values).mean()) for k in BASE_NS}
        n_star = min(nloss, key=nloss.get)
        base_cols = {"laplace_freq": f"lap{n_star}", "same_quarter_last_year": "lap1", "same_quarter_freq_3y": "lap3"}
        cal, pv, pt = {}, {}, {}
        groups = V.course_idx.values
        for name, kind in CAL_KIND.items():
            raw = V[f"raw_{name}"].values
            cal[name] = Calibrator(kind).fit(raw, yv)
            pv[name] = oof_calibrate(raw, yv, groups, kind)
            pt[name] = cal[name].predict(Te[f"raw_{name}"].values)
        val_ll = {f"{n}_cal": float(row_loss(yv, pv[n]).mean()) for n in pv}
        val_ll_raw = {n: float(row_loss(yv, np.clip(V[f"raw_{n}"].values, EPS, 1 - EPS)).mean()) for n in pv}
        base_val_ll = {k: float(row_loss(yv, V[c].values).mean()) for k, c in base_cols.items()}
        chosen = min(pv, key=lambda n: val_ll[f"{n}_cal"])
        best_base = min(base_val_ll, key=base_val_ll.get)
        ship_model = val_ll[f"{chosen}_cal"] < base_val_ll[best_base]
        shipped = f"{chosen}_calibrated" if ship_model else "laplace_freq"
        log.info("offering ship rule: %s val LL %.4f vs %s %.4f -> %s", chosen, val_ll[f"{chosen}_cal"], best_base,
                 base_val_ll[best_base], shipped)

        val_p = {f"{n}_cal": pv[n] for n in pv} | {n: np.clip(V[f"raw_{n}"].values, EPS, 1 - EPS) for n in pv} | \
                {k: V[c].values for k, c in base_cols.items()}
        test_p = {f"{n}_cal": pt[n] for n in pt} | {n: np.clip(Te[f"raw_{n}"].values, EPS, 1 - EPS) for n in pt} | \
                 {k: Te[c].values for k, c in base_cols.items()}
        val_res = {k: metrics_by_h(yv, p, V.h.values) for k, p in val_p.items()}
        test_res = {k: metrics_by_h(yt, p, Te.h.values) for k, p in test_p.items()}
        ci_test, ci_val = {}, {}
        for n in pv:
            key = f"{n}_cal"
            ci_test[key] = {"vs_" + best_base: cluster_bootstrap(Te.course_idx.values, row_loss(yt, test_p[key]) - row_loss(yt, test_p[best_base]))}
            ci_val[key] = {"vs_" + best_base: cluster_bootstrap(V.course_idx.values, row_loss(yv, val_p[key]) - row_loss(yv, val_p[best_base]))}
        key = f"{chosen}_cal"
        shipped_vs_base = ci_test[key]["vs_" + best_base]
        by_h_ci = {}
        for hh in HORIZONS:
            mh = Te.h.values == hh
            if mh.any():
                by_h_ci[hh] = cluster_bootstrap(Te.course_idx.values[mh], (row_loss(yt, test_p[key]) - row_loss(yt, test_p[best_base]))[mh], b=300)
        f1_ci = cluster_bootstrap_f1(Te.course_idx.values, yt, test_p[key], test_p[best_base])

        def finish(df):
            out = pd.DataFrame(dict(cutoff_code=[_qcode(i) for i in df.origin], course_id=np.array(P.courses)[df.course_idx.values],
                                    quarter_code=[_qcode(i) for i in df.target], h=df.h.astype(int).values))
            out["p_model"] = np.round(cal[chosen].predict(df[f"raw_{chosen}"].values), 6)
            out["p_freq"] = np.round(df[f"lap{n_star}"].values.astype(float), 6)
            return out
        probs = pd.concat([finish(R["bt"]), finish(serve)], ignore_index=True)
        use_model = ship_model
        pred = serve[serve.h.between(1, 12)]
        fin = finish(pred)
        prob = fin.p_model if use_model else fin.p_freq
        src = f"model_{chosen}_calibrated" if use_model else f"laplace_freq_n{n_star}"
        preds = pd.DataFrame(dict(course_id=fin.course_id, quarter_code=fin.quarter_code, prob=prob.round(6),
                                  predicted=prob >= 0.5, source=src))

        qc = P.quarter_counts
        cov = {_qcode(i): qc.get(i, 0) for i in range(P.last_graded_idx - 11, P.last_graded_idx + 1)}
        runtime = time.perf_counter() - t_start
        fit_tot = {k: round(sum(v[k] for y_, v in R["fit_times"].items()), 1) for k in ("logreg", "hist_gbm")}
        rep = dict(
            label_source=label_source,
            label_source_note=("grade records only (default): the label source is constant across the series" if primary else
                               "SECONDARY CHECK: union of grade records and API schedules; the source shifts at 20242"),
            horizons=list(HORIZONS), population="courses with a grade-offering in the 16 quarters ending at the cutoff",
            backtest_cutoffs=[_qcode(c) for c in R["cuts"]], serving_cutoff=_qcode(P.idx1), cutoff_selection="all (every Winter and Fall 2013-2024; one model fit per cutoff year)",
            test_cutoff=_qcode(max(R["cuts"])), validation_targets=[VAL_FIRST, VAL_LAST],
            validation_year=[_qcode(i) for i in range(quarter_index(VAL_FIRST), quarter_index(VAL_LAST) + 1)],
            test_year=[_qcode(i) for i in range(quarter_index(TEST_FIRST), last_eval + 1)],
            test_targets=[TEST_FIRST, _qcode(last_eval)],
            train_rows=int(R["fit_times"]["serving"]["train_rows"]), test_rows=int(len(Te)), validation_rows=int(len(V)),
            test_courses=int(Te.course_idx.nunique()), label_sources=P.sources,
            courses_with_offerings_per_quarter_last12=cov,
            laplace_n_tuned_on_validation=int(n_star), laplace_val_log_loss_by_n={str(k): v for k, v in nloss.items()},
            validation=dict(models=val_res, baselines={k: val_res[k] for k in base_cols}, log_loss_calibrated_oof=val_ll,
                            log_loss_uncalibrated=val_ll_raw, baseline_log_loss=base_val_ll, chosen_model=chosen,
                            strongest_baseline=best_base, bootstrap_vs_best_baseline=ci_val,
                            note="calibrated validation numbers are out-of-fold (5-fold, course-grouped); the shipped calibrators are fit on all validation rows"),
            test=dict(model=dict(name=chosen, **{k: v for k, v in test_res[key]["overall"].items()}),
                      **{k: test_res[k]["overall"] for k in test_res}),
            test_by_horizon={k: v["by_horizon"] for k, v in test_res.items()},
            test_bootstrap_log_loss_diff_vs_best_baseline=ci_test, shipped_vs_best_baseline_by_horizon=by_h_ci,
            strongest_baseline_on_validation=best_base,
            log_loss_diff_model_minus_baseline_ci95=shipped_vs_base["ci95"], log_loss_diff_model_minus_baseline=shipped_vs_base["diff"],
            f1_diff_model_minus_baseline_ci95=f1_ci, f1_note="F1 at the 0.5 probability threshold, kept for the README script; log loss is primary",
            model_significantly_better=bool(shipped_vs_base["ci95"][1] < 0),
            model_beats_baseline_on_validation=bool(ship_model), shipped=shipped, shipped_source=src,
            ship_rule="ship the best learned model iff its out-of-fold calibrated validation log loss < best baseline's; else Laplace frequency",
            runtime_s=round(runtime, 1), fit_seconds_total=fit_tot, train_rows_by_year={str(k): v["train_rows"] for k, v in R["fit_times"].items()},
            label_caveats=[
                "Daily Nexus grade data only includes classes with >=5 students, so grade-only labels miss small classes.",
                "Labels are grade records only. The UCSB API schedules (from 20242, includes small classes) are not mixed in; "
                "offering_union_check.json repeats the evaluation with the union labels as a secondary check.",
                "Grade-record coverage drops in the most recent quarters (see courses_with_offerings_per_quarter_last12); "
                "some of the late test 'not offered' labels may be missing grade data rather than cancelled classes.",
                "Calibrators are fit on 2014-2018 validation targets and applied to later refit models; test ECE shows whether this transfers."])
        if not primary:
            slim = {k: v for k, v in rep.items() if k not in ("test_by_horizon",)}
            (C.REPORTS / "offering_union_check.json").write_text(json.dumps(slim, indent=1))
            log.info("union check: shipped=%s test LL model=%.4f base=%.4f", shipped, test_res[key]["overall"]["log_loss"],
                     test_res[best_base]["overall"]["log_loss"])
            return rep
        with eng.begin() as cx:
            from ..etl.load import copy_df
            cx.execute(text("DROP TABLE IF EXISTS offering_probs"))
            cx.execute(text("""CREATE TABLE offering_probs (cutoff_code TEXT, course_id TEXT, quarter_code TEXT, h INT,
                               p_model REAL, p_freq REAL, PRIMARY KEY (cutoff_code, course_id, quarter_code))"""))
            copy_df(cx, "offering_probs", probs)
            cx.execute(text("DROP TABLE IF EXISTS offering_predictions"))
            cx.execute(text("""CREATE TABLE offering_predictions (course_id TEXT, quarter_code TEXT,
                               prob NUMERIC, predicted BOOLEAN, source TEXT, PRIMARY KEY (course_id, quarter_code))"""))
            copy_df(cx, "offering_predictions", preds)
        rep["predictions_written"], rep["offering_probs_rows"] = int(len(preds)), int(len(probs))
        rep["runtime_s"] = round(time.perf_counter() - t_start, 1)
        (C.REPORTS / "offering.json").write_text(json.dumps(rep, indent=1))
        record("offering_model", chosen=chosen, shipped=shipped, test_log_loss=test_res[key]["overall"]["log_loss"],
               baseline_log_loss=test_res[best_base]["overall"]["log_loss"], predictions=len(preds))
        log.info("offering: shipped=%s test LL model=%.4f %s=%.4f CI=%s", shipped, test_res[key]["overall"]["log_loss"], best_base,
                 test_res[best_base]["overall"]["log_loss"], shipped_vs_base["ci95"])
        return rep


if __name__ == "__main__":
    run("union" if "--union-check" in sys.argv else "grades")
