"""Feature-group ablation for the course-offering model -> reports/offering_ablation.json.

For each variant, the gradient-boosting model is refit on exactly the protocol of unitree/models/offering.py (rolling origin,
one fit per year at the Winter cutoff, same fixed-seed training subsample, same validation-fitted isotonic calibration,
same validation and test rows) with one group of input features removed. The "full" variant must reproduce the shipped test
log loss in reports/offering.json; the script stops if it does not. Differences are paired, course-clustered bootstrap.

    python scripts/offering_ablation.py        (about 20 minutes on 2 cores; run in the background)
"""
from __future__ import annotations

import gc
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sqlalchemy import create_engine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from unitree import config as C  # noqa: E402
from unitree.ids import quarter_index  # noqa: E402
from unitree.models import offering as O  # noqa: E402

GROUPS = {
    "same_quarter_history": ["sq1", "sq2", "sq3", "sq4", "freq_sameq_3y", "freq_sameq_6", "freq_sameq_all", "n_sq"],
    "recent_activity": ["freq_any_4q", "freq_any_8q", "freq_any_16q", "since_last", "years_active", "n_off"],
    "enrollment": ["enr_mean8", "enr_trend", "enr_last"],
    "instructor": O.INSTR_FEATS,
    "course_attributes": ["level", "upper", "grad", "subject_code_id"],
}


def fit_variant(P, full, feats):
    cats = [feats.index("subject_code_id")] if "subject_code_id" in feats else None
    parts = []
    for y in O.BACKTEST_YEARS:
        fit_cut = quarter_index(f"{y}1")
        cuts = [c for c in O.backtest_cutoffs(P) if c // 4 == y]
        tr = full.loc[(full.origin <= fit_cut) & (full.target <= fit_cut) & (full.y >= 0), feats + ["y"]]
        if len(tr) > O.MAX_TRAIN_ROWS:
            tr = tr.sample(O.MAX_TRAIN_ROWS, random_state=0)
        te = full[full.origin.isin(cuts)]
        Xtr, Xte = tr[feats].values.astype(np.float32), te[feats].values.astype(np.float32)
        dead = np.isnan(Xtr).all(0)
        Xtr[:, dead], Xte[:, dead] = 0.0, 0.0
        m = HistGradientBoostingClassifier(max_iter=150, learning_rate=0.1, max_leaf_nodes=31, min_samples_leaf=100,
                                           l2_regularization=1.0, categorical_features=cats, random_state=0).fit(Xtr, tr.y.values)
        out = te[["origin", "course_idx", "target", "y", "h"]].copy()
        out["raw"] = m.predict_proba(Xte)[:, 1]
        parts.append(out)
        del Xtr, Xte, m, tr
        gc.collect()
    return pd.concat(parts, ignore_index=True)


def score(bt, last_eval):
    bt = bt[bt.target <= last_eval]
    tcode = bt.target // 4 * 10 + bt.target % 4 + 1
    val_m = ((tcode >= int(O.VAL_FIRST)) & (tcode <= int(O.VAL_LAST))).values & (bt.y >= 0).values
    test_m = (tcode >= int(O.TEST_FIRST)).values & (bt.y >= 0).values
    V, Te = bt[val_m], bt[test_m]
    cal = O.Calibrator("isotonic").fit(V.raw.values, V.y.values.astype(int))
    yt = Te.y.values.astype(int)
    p = cal.predict(Te.raw.values)
    return Te.course_idx.values, yt, p, O.row_loss(yt, p), O.row_loss(yt, np.clip(Te.raw.values, O.EPS, 1 - O.EPS))


def main():
    t0 = time.perf_counter()
    eng = create_engine(C.DATABASE_URL)
    P = O.Panel(eng, "grades")
    full = P.frame(range(P.idx0 + 8, P.idx1 + 1))
    last_eval = P.last_graded_idx
    shipped = json.load(open(ROOT / "reports/offering.json"))["test"]["hist_gbm_cal"]["log_loss"]
    variants = {"full": list(O.FEATS)}
    for g, cols in GROUPS.items():
        variants[f"drop_{g}"] = [f for f in O.FEATS if f not in cols]
    res, base_loss = {}, None
    for name, feats in variants.items():
        t1 = time.perf_counter()
        course, yt, p, loss, raw_loss = score(fit_variant(P, full, feats), last_eval)
        if name == "full":
            if abs(loss.mean() - shipped) > 5e-4:
                raise SystemExit(f"full variant {loss.mean():.4f} does not reproduce shipped {shipped:.4f}")
            base_loss = loss
        d = None if name == "full" else O.cluster_bootstrap(course, loss - base_loss)
        res[name] = dict(features_used=len(feats), dropped=[f for f in O.FEATS if f not in feats], test_rows=int(len(yt)),
                         log_loss_calibrated=float(loss.mean()), log_loss_raw=float(raw_loss.mean()),
                         brier_calibrated=float(np.mean((p - yt) ** 2)),
                         log_loss_minus_full=None if d is None else d, seconds=round(time.perf_counter() - t1, 1))
        print(name, res[name]["log_loss_calibrated"], d, flush=True)
    rep = dict(note=("Each variant refits the shipped gradient-boosting model (same hyperparameters, rolling origin, fixed-seed "
                     "subsample, validation-fitted isotonic calibration) with one feature group removed. Differences are paired "
                     "and course-clustered (95% CI); positive means the variant is worse than the full model. Groups overlap in "
                     "information (for example same-quarter history and recent activity), so a small drop for one group does "
                     "not mean its information is unused."),
               shipped_full_log_loss=shipped, groups={g: c for g, c in GROUPS.items()}, variants=res,
               runtime_s=round(time.perf_counter() - t0, 1))
    (C.REPORTS / "offering_ablation.json").write_text(json.dumps(rep, indent=1))
    return rep


if __name__ == "__main__":
    main()
