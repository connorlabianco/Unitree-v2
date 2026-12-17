"""Offering model: leakage, baselines, calibration and bootstrap checks on a synthetic panel (no database needed)."""
import numpy as np
import pandas as pd
import pytest

from unitree.models import offering as O

N_COURSES, N_COLS, N_INSTR = 120, 60, 25
FEAT_COLS = O.FEATS + [f"lap{k}" for k in O.BASE_NS]


def synth(seed=0):
    rng = np.random.default_rng(seed)
    rate = rng.uniform(0.05, 0.9, N_COURSES)
    season = np.tile(rng.uniform(0.3, 1.0, 4), N_COLS // 4 + 1)[:N_COLS]
    Om = rng.random((N_COURSES, N_COLS)) < rate[:, None] * season[None, :]
    E = np.where(Om, rng.integers(5, 300, Om.shape).astype(float), np.nan)
    c, q = np.where(Om)
    ii = rng.integers(0, N_INSTR, len(c))
    return Om, E, rng.integers(0, 300, N_COURSES), rng.integers(0, 6, N_COURSES), c, q, ii


def panel_from(Om, E, lev, subj, c, q, ii):
    return O.Panel.from_arrays(Om, E, lev, subj, c, q, ii, idx0=8000)


def test_features_do_not_depend_on_columns_after_cutoff():
    Om, E, lev, subj, c, q, ii = synth()
    cutoff_col = 40
    cutoff = 8000 + cutoff_col
    rng = np.random.default_rng(1)
    Om2, E2 = Om.copy(), E.copy()
    Om2[:, cutoff_col + 1:] = rng.random((N_COURSES, N_COLS - cutoff_col - 1)) < 0.5  # scramble the future
    E2[:, cutoff_col + 1:] = rng.integers(1, 999, (N_COURSES, N_COLS - cutoff_col - 1)).astype(float)
    late = q > cutoff_col
    ii2, q2, c2 = ii.copy(), q.copy(), c.copy()
    ii2[late] = rng.integers(0, N_INSTR, late.sum())  # other instructors in the future
    c2[late] = rng.integers(0, N_COURSES, late.sum())
    a, b = panel_from(Om, E, lev, subj, c, q, ii), panel_from(Om2, E2, lev, subj, c2, q2, ii2)
    for h in (1, 4, 7, 12):
        fa, fb = a.features(cutoff, h), b.features(cutoff, h)
        pd.testing.assert_frame_equal(fa[FEAT_COLS + ["course_idx"]], fb[FEAT_COLS + ["course_idx"]])
        assert not (fa.y == fb.y).all()  # the label (target column) is what changed, and it is not a feature


def test_features_do_react_to_the_past():
    Om, E, lev, subj, c, q, ii = synth()
    cutoff = 8040
    Om2 = Om.copy()
    Om2[:, 30:41] = ~Om2[:, 30:41]  # change history inside the window
    fa = panel_from(Om, E, lev, subj, c, q, ii).features(cutoff, 2)
    fb = panel_from(Om2, E, lev, subj, c, q, ii).features(cutoff, 2)
    assert not fa[["freq_any_8q", "since_last"]].equals(fb[["freq_any_8q", "since_last"]])


def test_population_is_the_16_quarters_before_cutoff():
    Om, E, lev, subj, c, q, ii = synth()
    P = panel_from(Om, E, lev, subj, c, q, ii)
    cutoff = 8045
    f = P.features(cutoff, 1)
    expected = np.where(Om[:, 45 - 15: 46].any(1))[0]
    assert sorted(f.course_idx.tolist()) == expected.tolist()
    assert (f.target == cutoff + 1).all()


def test_instructor_features_use_past_instructors_only():
    Om, E, lev, subj, c, q, ii = synth()
    cutoff = 8040
    ii2 = ii.copy()
    ii2[q > 40] = (ii2[q > 40] + 3) % N_INSTR
    fa = panel_from(Om, E, lev, subj, c, q, ii).features(cutoff, 3)
    fb = panel_from(Om, E, lev, subj, c, q, ii2).features(cutoff, 3)
    assert fa[O.INSTR_FEATS].equals(fb[O.INSTR_FEATS])
    assert fa.instr_n12.max() > 0


def test_laplace_baseline_is_a_smoothed_probability():
    Om, E, lev, subj, c, q, ii = synth()
    P = panel_from(Om, E, lev, subj, c, q, ii)
    f = P.features(8043, 4)  # t = 8047; last same-quarter occurrence at/before cutoff is t-4 = 8043
    t_col = 47
    for k in O.BASE_NS:
        cols = [t_col - 4 * j for j in range(1, k + 1) if t_col - 4 * j >= 0]
        kk = Om[f.course_idx.values][:, cols].sum(1)
        np.testing.assert_allclose(f[f"lap{k}"].values, (kk + 1) / (len(cols) + 2), rtol=1e-6)
    assert f.lap1.min() > 0 and f.lap8.max() < 1  # never 0 or 1


def test_metrics_perfect_calibration_and_bins():
    rng = np.random.default_rng(0)
    p = rng.uniform(0.02, 0.98, 20000)
    y = (rng.random(20000) < p).astype(int)
    m = O.metrics(y, p)
    assert m["ece"] < 0.02
    assert sum(r["n"] for r in m["reliability"]) == 20000
    assert m["log_loss"] < O.metrics(y, np.full_like(p, y.mean()))["log_loss"]
    assert 0.5 < m["roc_auc"] if "roc_auc" in m else m["auc"] > 0.5
    bad = O.metrics(y, np.clip(p * 0.2, 0.001, 0.999))
    assert bad["ece"] > m["ece"] + 0.1  # miscalibrated scores have large ECE


def test_calibrators_fit_on_given_data_and_stay_in_bounds():
    rng = np.random.default_rng(0)
    p = rng.uniform(0, 1, 5000)
    y = (rng.random(5000) < p ** 2).astype(int)  # raw scores are over-confident
    for kind in ("platt", "isotonic"):
        cal = O.Calibrator(kind).fit(p, y)
        q = cal.predict(p)
        assert q.min() >= O.EPS and q.max() <= 1 - O.EPS
        assert O.metrics(y, q)["ece"] < O.metrics(y, p)["ece"]


def test_cluster_bootstrap_detects_a_real_difference_and_not_a_null():
    rng = np.random.default_rng(0)
    course = np.repeat(np.arange(200), 10)
    d = rng.normal(-0.05, 0.1, 200)[course] + rng.normal(0, 0.05, 2000)
    r = O.cluster_bootstrap(course, d, b=300)
    assert r["ci95"][1] < 0 and r["ci95"][0] < r["diff"] < r["ci95"][1]
    null = O.cluster_bootstrap(course, rng.normal(0, 0.1, 200)[course], b=300)
    assert null["ci95"][0] < 0 < null["ci95"][1] or abs(null["diff"]) < 0.05


def test_fit_predict_respects_the_label_horizon():
    """A model fit at fit_cut must only see rows whose target is <= fit_cut (rolling origin)."""
    Om, E, lev, subj, c, q, ii = synth()
    P = panel_from(Om, E, lev, subj, c, q, ii)
    full = P.frame(range(8008, 8000 + N_COLS), horizons=(1, 2, 3))
    fit_cut = 8040
    te, times = O.fit_predict(P, full, fit_cut, [8040])
    tr = full[(full.origin <= fit_cut) & (full.target <= fit_cut) & (full.y >= 0)]
    assert times["train_rows"] == len(tr)
    assert tr.target.max() <= fit_cut
    assert {"raw_logreg", "raw_hist_gbm"} <= set(te.columns)
    assert te[["raw_logreg", "raw_hist_gbm"]].apply(lambda s: s.between(0, 1).all()).all()


@pytest.mark.parametrize("bad", ["", "api"])
def test_label_source_is_validated(bad):
    with pytest.raises(ValueError):
        O.Panel(None, bad)
