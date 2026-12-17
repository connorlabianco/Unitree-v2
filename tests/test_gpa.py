import numpy as np
import pandas as pd

from unitree.models.gpa import History, boot_diff, conformal, coverage, selection_cells, size_bucket, wmae


def _obs(extra_future=None):
    rows = []
    for c, base in (("A 1", 3.0), ("A 2", 3.6), ("B 1", 3.3)):
        for q in range(100, 112):
            rows.append(dict(course_id=c, qidx=q, n=40.0, mean=base + 0.01 * (q % 3), level_band="upper"))
    df = pd.DataFrame(rows)
    if extra_future is not None:
        df = pd.concat([df, extra_future], ignore_index=True)
    df["subject"] = df.course_id.str.split().str[0]
    df["group"] = df.subject + "|" + df.level_band
    return df.sort_values(["course_id", "qidx"]).reset_index(drop=True)


def test_features_never_see_the_future():
    cutoff = 105
    a = History(_obs()).features("A 1", cutoff, 2)
    # wildly different grades AFTER the cutoff, plus an extra course that only exists later
    fut = pd.DataFrame([dict(course_id=c, qidx=q, n=500.0, mean=0.5, level_band="upper") for c in ("A 1", "A 2") for q in range(106, 120)])
    b = History(_obs(fut)).features("A 1", cutoff, 2)
    assert a == b


def test_no_history_means_no_features():
    assert History(_obs()).features("A 1", 99, 1) is None


def test_shrinkage_pulls_toward_the_subject_prior():
    f = History(_obs()).features("A 1", 111, 1)
    assert f["sh_1e+09_300"] > f["course_mean"]          # A 1 is below its subject mean, strong shrinkage moves it up
    assert f["sh_1e+09_10"] < f["sh_1e+09_300"]


def test_wmae_and_bucket_and_conformal_coverage():
    assert wmae(np.array([3.0, 4.0]), np.array([3.5, 4.0]), np.array([1.0, 3.0])) == 0.125
    assert list(size_bucket(np.array([5, 25, 60, 300]))) == [0, 1, 2, 3]
    rng = np.random.default_rng(0)
    df = pd.DataFrame(dict(y=rng.normal(3.3, 0.2, 4000), mean_n=rng.integers(5, 300, 4000), pred=3.3))
    cq = conformal(df.iloc[:2000], "pred")
    cov = coverage(df.iloc[2000:], "pred", cq)
    assert abs(cov["80"] - 0.8) < 0.04 and abs(cov["90"] - 0.9) < 0.04


def test_selection_gain_is_zero_for_a_useless_predictor_and_oracle_is_max():
    rows = [dict(course_id=f"X {i}", qidx=q, y=2.5 + 0.1 * i, w=30.0, good=i, flat=1.0) for q in range(300) for i in range(8)]
    cells = selection_cells(pd.DataFrame(rows), [(frozenset(f"X {i}" for i in range(8)), 2)], ["good", "flat"])
    assert len(cells) == 300
    assert np.allclose(cells.gain_good, cells.oracle_gain)           # ranking by the truth captures all of the oracle gain
    assert abs(cells.gain_flat.mean()) < 0.03                         # ties carry no information: expected gain 0


def test_boot_diff_sign():
    rng = np.random.default_rng(0)
    df = pd.DataFrame(dict(course_id=[f"C {i}" for i in range(200)], y=3.0, w=1.0, good=3.05, bad=3.5))
    lo, hi = boot_diff(df, "good", "bad", rng, B=200)
    assert hi < 0
