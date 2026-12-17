"""Does more compute help the offering model?  -> reports/offering_scale.json

Same rolling-origin protocol, calibration, validation and test rows as unitree/models/offering.py; only the training budget
changes. Configurations:

  shipped             training rows capped at 1.5M (fixed-seed subsample), 150 trees x 31 leaves (what ships)
  shipped_seed1       same, a different subsample seed (how much does the subsample alone move the score?)
  uncapped            no row cap, same trees
  uncapped_big_*      no row cap, larger / slower boosting settings (a small hyperparameter grid)

The configuration to report as "tuned" is chosen on VALIDATION log loss only; test numbers are shown for every
configuration, as paired course-clustered differences against `shipped`, and nothing is selected on them.

Inputs come either from the project database (default) or, for a machine without it, from four parquet files written
from the same four queries Panel runs (folder given by --data). Usage:

    python scripts/offering_scale.py [--data DIR] [--out reports/offering_scale.json] [--smoke]

--smoke trains tiny models (5 trees, 100k rows) to check the plumbing in a minute; it writes nothing unless --out is given.
"""
from __future__ import annotations

import argparse
import contextlib
import gc
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from unitree.ids import quarter_index  # noqa: E402
from unitree.models import offering as O  # noqa: E402

CONFIGS = {
    "shipped": dict(cap=O.MAX_TRAIN_ROWS, seed=0, hgb=dict(max_iter=150, learning_rate=0.1, max_leaf_nodes=31, min_samples_leaf=100)),
    "shipped_seed1": dict(cap=O.MAX_TRAIN_ROWS, seed=1, hgb=dict(max_iter=150, learning_rate=0.1, max_leaf_nodes=31, min_samples_leaf=100)),
    "uncapped": dict(cap=None, seed=0, hgb=dict(max_iter=150, learning_rate=0.1, max_leaf_nodes=31, min_samples_leaf=100)),
    "uncapped_big_a": dict(cap=None, seed=0, hgb=dict(max_iter=300, learning_rate=0.05, max_leaf_nodes=63, min_samples_leaf=100)),
    "uncapped_big_b": dict(cap=None, seed=0, hgb=dict(max_iter=300, learning_rate=0.05, max_leaf_nodes=31, min_samples_leaf=300)),
}


class _Conn(contextlib.AbstractContextManager):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _Engine:
    def connect(self):
        return _Conn()


def patch_sql(data: Path):
    """Make Panel read the four parquet files instead of the database."""
    frames = {k: pd.read_parquet(data / f"{k}.parquet") for k in ("off", "enr", "ins", "crs")}

    def fake(q, cx):
        s = str(q)
        if "course_offerings" in s:
            return frames["off"].copy()
        if "sum(g.n_letter)" in s:
            return frames["enr"].copy()
        if "instructor_id" in s:
            return frames["ins"].copy()
        if "from courses" in s:
            return frames["crs"].copy()
        raise ValueError(s)

    O.pd.read_sql = fake


def fit_config(P, full, feats, cfg, smoke):
    cats = [feats.index("subject_code_id")]
    parts = []
    for y in O.BACKTEST_YEARS:
        fit_cut = quarter_index(f"{y}1")
        cuts = [c for c in O.backtest_cutoffs(P) if c // 4 == y]
        tr = full.loc[(full.origin <= fit_cut) & (full.target <= fit_cut) & (full.y >= 0), feats + ["y"]]
        cap = 100_000 if smoke else cfg["cap"]
        if cap and len(tr) > cap:
            tr = tr.sample(cap, random_state=cfg["seed"])
        te = full[full.origin.isin(cuts)]
        Xtr, Xte = tr[feats].values.astype(np.float32), te[feats].values.astype(np.float32)
        dead = np.isnan(Xtr).all(0)
        Xtr[:, dead], Xte[:, dead] = 0.0, 0.0
        hgb = dict(cfg["hgb"], max_iter=5) if smoke else cfg["hgb"]
        m = HistGradientBoostingClassifier(l2_regularization=1.0, categorical_features=cats, random_state=0, **hgb).fit(Xtr, tr.y.values)
        out = te[["origin", "course_idx", "target", "y", "h"]].copy()
        out["raw"] = m.predict_proba(Xte)[:, 1]
        parts.append(out)
        del Xtr, Xte, m, tr
        gc.collect()
    return pd.concat(parts, ignore_index=True)


def split(bt, last_eval):
    bt = bt[bt.target <= last_eval]
    tcode = bt.target // 4 * 10 + bt.target % 4 + 1
    val_m = ((tcode >= int(O.VAL_FIRST)) & (tcode <= int(O.VAL_LAST))).values & (bt.y >= 0).values
    test_m = (tcode >= int(O.TEST_FIRST)).values & (bt.y >= 0).values
    return bt[val_m], bt[test_m]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--smoke", action="store_true")
    a = ap.parse_args()
    t0 = time.perf_counter()
    if a.data:
        patch_sql(Path(a.data))
        eng = _Engine()
    else:
        from sqlalchemy import create_engine

        from unitree import config as C
        eng = create_engine(C.DATABASE_URL)
    P = O.Panel(eng, "grades")
    full = P.frame(range(P.idx0 + 8, P.idx1 + 1))
    feats = list(O.FEATS)
    last_eval = P.last_graded_idx
    res, test_loss, courses = {}, {}, None
    names = ["shipped", "uncapped"] if a.smoke else list(CONFIGS)
    for name in names:
        t1 = time.perf_counter()
        V, Te = split(fit_config(P, full, feats, CONFIGS[name], a.smoke), last_eval)
        cal = O.Calibrator("isotonic").fit(V.raw.values, V.y.values.astype(int))
        yv, yt = V.y.values.astype(int), Te.y.values.astype(int)
        # validation log loss uses out-of-fold calibration, as in the shipped selection rule
        pv = O.oof_calibrate(V.raw.values, yv, V.course_idx.values, "isotonic")
        pt = cal.predict(Te.raw.values)
        test_loss[name], courses = O.row_loss(yt, pt), Te.course_idx.values
        res[name] = dict(config=CONFIGS[name], validation_log_loss_oof_calibrated=float(O.row_loss(yv, pv).mean()),
                         test_log_loss_calibrated=float(test_loss[name].mean()), test_log_loss_raw=float(O.row_loss(yt, np.clip(Te.raw.values, O.EPS, 1 - O.EPS)).mean()),
                         test_brier_calibrated=float(np.mean((pt - yt) ** 2)), test_rows=int(len(yt)), seconds=round(time.perf_counter() - t1, 1))
        print(name, {k: res[name][k] for k in ("validation_log_loss_oof_calibrated", "test_log_loss_calibrated", "seconds")}, flush=True)
    for name in names:
        if name != "shipped":
            res[name]["test_log_loss_minus_shipped"] = O.cluster_bootstrap(courses, test_loss[name] - test_loss["shipped"])
    big = [n for n in names if n.startswith("uncapped")]
    chosen = min(big, key=lambda n: res[n]["validation_log_loss_oof_calibrated"])
    rep = dict(
        note=("Training-budget check for the offering model: same protocol and test rows as the shipped model, more rows and larger "
              "boosting settings. `chosen_on_validation` is picked among the uncapped configurations by validation log loss only. "
              "Differences are variant minus shipped (negative is better), paired and course-clustered."),
        smoke=a.smoke, chosen_on_validation=chosen, shipped_reference_log_loss=float(json.load(open(ROOT / "reports/offering.json"))["test"]["hist_gbm_cal"]["log_loss"])
        if (ROOT / "reports/offering.json").exists() else None,
        variants=res, cpu_count=os.cpu_count(), runtime_s=round(time.perf_counter() - t0, 1))
    out = a.out or (None if a.smoke else str(ROOT / "reports/offering_scale.json"))
    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(json.dumps(rep, indent=1))
    print("chosen on validation:", chosen)
    return rep


if __name__ == "__main__":
    main()
