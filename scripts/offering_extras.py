"""Extra evidence for the offering model, computed from the stored backtest probabilities (no refit), written to
reports/offering_extras.json.

  1. A fair baseline: the Laplace same-quarter frequency passed through the SAME validation-fitted isotonic calibrator the
     model gets, so calibration error and log loss are compared on equal footing.
  2. A second interval for the log-loss difference that resamples circular blocks of 4 consecutive TARGET QUARTERS instead of
     courses, which respects shocks shared by every course in one quarter (e.g. the COVID terms).
  3. A self-check: the log losses recomputed here from the table must equal reports/offering.json.

Inputs: table offering_probs (p_model = calibrated gradient boosting, p_freq = tuned Laplace baseline, for every backtest cutoff
and horizon) and the grade-record labels in course_offerings. Run: python scripts/offering_extras.py (about 1 minute).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from unitree import config as C  # noqa: E402
from unitree.models import offering as O  # noqa: E402


def block_bootstrap(target, d, block=4, b=1000, seed=0):
    """Circular moving-block bootstrap over distinct target quarters of the mean of d (per-row loss differences)."""
    qs, inv = np.unique(target, return_inverse=True)
    sd, nn = np.bincount(inv, weights=d), np.bincount(inv).astype(float)
    T = len(qs)
    rng = np.random.default_rng(seed)
    nb = int(np.ceil(T / block))
    out = np.empty(b)
    for i in range(b):
        starts = rng.integers(0, T, nb)
        idx = ((starts[:, None] + np.arange(block)[None, :]) % T).ravel()[:T]
        out[i] = sd[idx].sum() / nn[idx].sum()
    return dict(diff=float(d.mean()), ci95=[float(np.percentile(out, 2.5)), float(np.percentile(out, 97.5))], n_target_quarters=int(T))


def main() -> dict:
    eng = create_engine(C.DATABASE_URL)
    with eng.connect() as cx:
        df = pd.read_sql(text("""select p.course_id, p.quarter_code, p.h, p.p_model, p.p_freq,
                                        coalesce(o.in_grades, false) as y
                                 from offering_probs p left join course_offerings o using (course_id, quarter_code)"""), cx)
        last_graded = cx.execute(text("select max(quarter_code) from course_offerings where in_grades")).scalar()
    df["y"] = df.y.astype(int)
    df = df[df.quarter_code <= last_graded]
    val = df[(df.quarter_code >= O.VAL_FIRST) & (df.quarter_code <= O.VAL_LAST)]
    te = df[df.quarter_code >= O.TEST_FIRST]
    yv, yt = val.y.values, te.y.values
    cal_lap = O.Calibrator("isotonic").fit(val.p_freq.values, yv)
    p_gbm, p_lap = te.p_model.values, te.p_freq.values
    p_lap_cal = cal_lap.predict(p_lap)
    out = dict(test_rows=int(len(te)), validation_rows=int(len(val)),
               models={n: O.metrics(yt, p) for n, p in (("gbm_calibrated", p_gbm), ("laplace_raw", p_lap), ("laplace_isotonic_calibrated", p_lap_cal))})
    rep = json.loads((C.REPORTS / "offering.json").read_text())
    out["self_check_vs_offering_json"] = dict(
        gbm_log_loss_here=out["models"]["gbm_calibrated"]["log_loss"], gbm_log_loss_report=rep["test"]["hist_gbm_cal"]["log_loss"],
        laplace_log_loss_here=out["models"]["laplace_raw"]["log_loss"], laplace_log_loss_report=rep["test"]["laplace_freq"]["log_loss"],
        rows_here=int(len(te)), rows_report=int(rep["test_rows"]))
    for tag, base in (("raw_baseline", p_lap), ("calibrated_baseline", p_lap_cal)):
        d = O.row_loss(yt, p_gbm) - O.row_loss(yt, base)
        out[f"log_loss_diff_vs_{tag}"] = dict(course_clustered=O.cluster_bootstrap(pd.factorize(te.course_id)[0], d),
                                              quarter_block=block_bootstrap(te.quarter_code.values, d))
    (C.REPORTS / "offering_extras.json").write_text(json.dumps(out, indent=1))
    print(json.dumps({k: v for k, v in out.items() if k != "models"}, indent=1))
    print({k: {m: round(v[m], 4) for m in ("log_loss", "brier", "ece")} for k, v in out["models"].items()})
    return out


if __name__ == "__main__":
    main()
