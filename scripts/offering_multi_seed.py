"""Does extra training compute beat seed-to-seed noise in the offering model?  -> reports/offering_multi_seed.json

usage: python scripts/offering_multi_seed.py DATA OUTDIR [--smoke]

DATA holds the four parquet files written by scripts/build_offering_inputs.py.

Fixed before running:
  * configurations: shipped, uncapped, uncapped_big_a (settings read from scripts/offering_scale.py)
  * the seed sets BOTH the row subsample and the booster's random_state
  * seed 0 only checks that the test scores in reports/offering_scale.json are reproduced; seeds 1-5 are the analysis
  * main comparisons: uncapped - shipped and uncapped_big_a - shipped, mean test log loss over seeds 1-5,
    95% Welch t interval across seeds. Nothing is selected on test.

The published report was made on a Slurm cluster with each configuration and seed fitted as its own job, using this
fitting and analysis code.
"""
from __future__ import annotations

import gc
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats
from sklearn.ensemble import HistGradientBoostingClassifier

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import offering_scale as S  # noqa: E402

from unitree.ids import quarter_index  # noqa: E402
from unitree.models import offering as O  # noqa: E402

NAMES = ["shipped", "uncapped", "uncapped_big_a"]


def fit(P, full, feats, cfg, seed, smoke):
    """offering_scale.fit_config with random_state=seed, also returning the trees actually built per year."""
    cats, parts, trees = [feats.index("subject_code_id")], [], {}
    for y in O.BACKTEST_YEARS:
        fit_cut = quarter_index(f"{y}1")
        cuts = [c for c in O.backtest_cutoffs(P) if c // 4 == y]
        tr = full.loc[(full.origin <= fit_cut) & (full.target <= fit_cut) & (full.y >= 0), feats + ["y"]]
        cap = 100_000 if smoke else cfg["cap"]
        if cap and len(tr) > cap:
            tr = tr.sample(cap, random_state=seed)
        te = full[full.origin.isin(cuts)]
        Xtr, Xte = tr[feats].values.astype(np.float32), te[feats].values.astype(np.float32)
        dead = np.isnan(Xtr).all(0)
        Xtr[:, dead], Xte[:, dead] = 0.0, 0.0
        hgb = dict(cfg["hgb"], max_iter=5) if smoke else cfg["hgb"]
        m = HistGradientBoostingClassifier(l2_regularization=1.0, categorical_features=cats, random_state=seed, **hgb).fit(Xtr, tr.y.values)
        trees[str(y)] = int(m.n_iter_)
        out = te[["origin", "course_idx", "target", "y", "h"]].copy()
        out["raw"] = m.predict_proba(Xte)[:, 1]
        parts.append(out)
        del Xtr, Xte, m, tr
        gc.collect()
    return pd.concat(parts, ignore_index=True), trees


def welch(a, b):
    a, b = np.asarray(a), np.asarray(b)
    ci = stats.ttest_ind(a, b, equal_var=False).confidence_interval(0.95)
    return dict(diff=float(a.mean() - b.mean()), ci95_across_seeds=[float(ci.low), float(ci.high)])


def main():
    data, outdir, smoke = Path(sys.argv[1]), Path(sys.argv[2]), "--smoke" in sys.argv[3:]
    seeds = [0, 1, 2] if smoke else [0, 1, 2, 3, 4, 5]
    expect = {k: v["test_log_loss_calibrated"] for k, v in json.loads((ROOT / "reports/offering_scale.json").read_text())["variants"].items()}
    outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    S.patch_sql(data)
    P = O.Panel(S._Engine(), "grades")
    full = P.frame(range(P.idx0 + 8, P.idx1 + 1))
    feats = list(O.FEATS)
    runs, loss_sum, courses = [], {n: 0.0 for n in NAMES}, None
    rep = dict(note=__doc__, smoke=smoke, seeds_checked=[0], seeds_analysed=seeds[1:], runs=runs)
    path = outdir / "offering_multi_seed.json"
    for seed in seeds:  # seed by seed, so an interrupted run still holds complete seeds
        for name in NAMES:
            t1 = time.perf_counter()
            bt, trees = fit(P, full, feats, S.CONFIGS[name], seed, smoke)
            V, Te = S.split(bt, P.last_graded_idx)
            yv, yt = V.y.values.astype(int), Te.y.values.astype(int)
            pv = O.oof_calibrate(V.raw.values, yv, V.course_idx.values, "isotonic")
            pt = O.Calibrator("isotonic").fit(V.raw.values, yv).predict(Te.raw.values)
            loss, courses = O.row_loss(yt, pt), Te.course_idx.values
            m = O.metrics(yt, pt)
            if seed:
                loss_sum[name] = loss_sum[name] + loss
            runs.append(dict(config=name, seed=seed, validation_log_loss=float(O.row_loss(yv, pv).mean()), test_log_loss=float(loss.mean()),
                             test_brier=m["brier"], test_ece=m["ece"], trees_per_year=trees, seconds=round(time.perf_counter() - t1, 1)))
            path.write_text(json.dumps(rep, indent=1))
            print(name, "seed", seed, {k: runs[-1][k] for k in ("validation_log_loss", "test_log_loss", "test_ece", "seconds")}, flush=True)
            if seed == 0 and not smoke and abs(runs[-1]["test_log_loss"] - expect[name]) > 1e-6:
                sys.exit(f"seed 0 of {name} does not reproduce reports/offering_scale.json ({expect[name]})")

    def get(n, f):
        return [r[f] for r in runs if r["config"] == n and r["seed"]]

    rep["summary"] = {n: {f: dict(mean=float(np.mean(get(n, f))), sd=float(np.std(get(n, f), ddof=1)), min=min(get(n, f)), max=max(get(n, f)))
                          for f in ("validation_log_loss", "test_log_loss", "test_brier", "test_ece")} for n in NAMES}
    pairs = [("uncapped", "shipped"), ("uncapped_big_a", "shipped"), ("uncapped_big_a", "uncapped")]
    rep["comparisons"] = {f"{a} - {b}": dict(test=welch(get(a, "test_log_loss"), get(b, "test_log_loss")),
                                             validation=welch(get(a, "validation_log_loss"), get(b, "validation_log_loss")),
                                             test_course_bootstrap_of_seed_mean=O.cluster_bootstrap(courses, (loss_sum[a] - loss_sum[b]) / (len(seeds) - 1)))
                          for a, b in pairs}
    rep["runtime_s"] = round(time.perf_counter() - t0, 1)
    path.write_text(json.dumps(rep, indent=1))
    print(json.dumps(dict(summary=rep["summary"], comparisons=rep["comparisons"]), indent=1))


if __name__ == "__main__":
    main()
