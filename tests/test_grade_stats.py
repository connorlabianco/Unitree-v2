import numpy as np

from unitree.stats.grades import GRADE_COLS, POINTS, bootstrap, ci, moments


def counts(**kw):
    return np.array([kw.get(c, 0) for c in GRADE_COLS], dtype=float)


def test_moments_match_hand_calculation():
    # 19 A, 4 A-, 1 B+, 2 F  (a real Nexus row: published avgGPA 3.6192...)
    m, _, pa, n = moments(counts(a=19, am=4, bp=1, f=2))
    assert n == 26 and abs(m - (19 * 4 + 4 * 3.7 + 3.3) / 26) < 1e-12
    assert abs(pa - 23 / 26) < 1e-12


def test_bootstrap_ci_covers_mean_and_narrows_with_n():
    rng = np.random.default_rng(0)
    small, large = counts(a=5, b=5), counts(a=500, b=500)
    ms, _, _, _ = moments(small)
    lo_s, hi_s = ci(bootstrap(small, rng)[0])
    lo_l, hi_l = ci(bootstrap(large, rng)[0])
    assert lo_s <= ms <= hi_s
    assert (hi_l - lo_l) < (hi_s - lo_s) / 5


def test_points_scale_is_monotone():
    order = ["ap", "a", "am", "bp", "b", "bm", "cp", "c", "cm", "dp", "d", "dm", "f"]
    vals = [POINTS[o] for o in order]
    assert vals == sorted(vals, reverse=True)
