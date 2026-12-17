"""Schedule-risk simulator and as-of data builder on a tiny hand-built world (no database)."""
import numpy as np

from tests.test_planner import world
from unitree.ids import index_to_code, quarter_index
from unitree.planner.asof import build_data_asof
from unitree.planner.plan import Data, Planner, offered
from unitree.planner.risk import _Analog, Grid, regular_quarters, simulate

COURSES = ("A 1", "B 2", "C 3", "D 4", "L 3")


class FakePanel:
    """The attributes asof.py uses: O, courses, idx0, idx1, col()."""

    def __init__(self, O, idx0):
        self.O, self.idx0, self.idx1 = O, idx0, idx0 + O.shape[1] - 1
        self.courses = [f"X {i}" for i in range(O.shape[0])]

    def col(self, idx):
        return idx - self.idx0


def all_probs(p, start="20271", n=33, only=None):
    s = quarter_index(start)
    return {(c, index_to_code(t)): (p if only is None or c not in only else only[c])
            for c in COURSES for t in regular_quarters(s, s + n)}


def sim_world():
    d = world()
    d.catalog = set(COURSES)
    return Planner(d)


def test_asof_ignores_everything_after_the_cutoff():
    rng = np.random.default_rng(0)
    idx0, cutoff = 8040, 8040 + 30
    O = rng.random((6, 44)) < 0.6
    O[5, :31] = False                       # course X 5 appears only after the cutoff
    probs = {("X 0", index_to_code(cutoff + 1)): 0.7, ("X 1", index_to_code(cutoff + 2)): 0.2}
    base = Data(units={}, trees={}, pred={}, hist={}, known=set(), majors={}, meta={}, catalog={f"X {i}" for i in range(6)})
    a = build_data_asof(base, FakePanel(O, idx0), probs, cutoff, None)
    O2 = O.copy()
    O2[:, 31:] = ~O2[:, 31:]                # rewrite the whole future
    O2[5, 31:] = True
    probs2 = {**probs, ("X 0", index_to_code(cutoff - 3)): 0.99}   # a probability for a quarter already observed
    b = build_data_asof(base, FakePanel(O2, idx0), probs2, cutoff, None)
    assert a.hist == b.hist and a.new_courses == b.new_courses == {"X 5"}
    assert a.prob == b.prob and a.pred_quarters == b.pred_quarters
    assert np.array_equal(a.analog["O"], b.analog["O"]) and a.analog["O"].shape[1] == 31


def test_asof_history_uses_the_last_three_same_quarter_occurrences():
    O = np.zeros((1, 40), bool)
    cut = 8040 + 39                          # idx0 is a Winter index (8040 % 4 == 0): column j has quarter type j % 4
    O[0, [3, 7, 11, 15, 19, 23, 27, 31, 35, 39]] = True   # always in the Fall column ...
    O[0, [0]] = True                         # ... and once, long ago, in Winter
    base = Data(units={}, trees={}, pred={}, hist={}, known=set(), majors={}, meta={}, catalog=set())
    d = build_data_asof(base, FakePanel(O, 8040), {}, cut, None)
    assert d.hist[("X 0", 4)] == 1.0 and ("X 0", 1) not in d.hist   # winter occurrence is older than the last 3


def test_offered_threshold_and_order():
    d = world()
    d.prob.update({("A 1", "20271"): 0.5, ("B 2", "20271"): 0.49})
    d.published_quarter, d.published = "20272", {"A 1"}
    assert offered(d, "A 1", "20271")[:2] == (True, "model")
    assert offered(d, "B 2", "20271")[0] is False
    assert offered(d, "A 1", "20272")[1] == "published UCSB schedule"
    d.new_courses = {"N 1"}
    assert offered(d, "N 1", "20271", assume_new=True)[1].startswith("new course")
    d.hist = {("A 1", 4): 1 / 3}
    assert offered(d, "A 1", "20254")[:2] == (True, "same-quarter history (last 3 occurrences)")   # outside the probability quarters


def test_simulate_is_deterministic_given_the_seed():
    probs = all_probs(0.7)
    a = simulate(sim_world(), "M", set(), "20271", probs, S=60, seed=3)
    b = simulate(sim_world(), "M", set(), "20271", probs, S=60, seed=3)
    c = simulate(sim_world(), "M", set(), "20271", probs, S=60, seed=4)
    assert a == b
    assert a["finish_dist"] != c["finish_dist"] or a["expected_delay"] != c["expected_delay"]
    assert 0 < a["p_on_time"] < 1 and "graduat" not in a["note"].split("not a probability of graduating")[0].lower()


def test_probability_one_means_no_delay():
    r = simulate(sim_world(), "M", set(), "20271", all_probs(1.0), S=40, seed=0)
    assert r["p_on_time"] == 1.0 and r["expected_delay"] == 0.0 and r["fragile"] == []


def test_a_required_course_that_never_runs_causes_delay_or_infeasibility():
    r = simulate(sim_world(), "M", set(), "20271", all_probs(1.0, only={"A 1": 0.0}), S=40, seed=0)
    assert r["p_on_time"] == 0.0 and r["expected_delay"] >= 1
    assert r["p_not_finished_in_window"] == 1.0   # A 1 is the root prerequisite: nothing can be rescheduled around it


def test_a_missing_course_with_a_later_run_delays_by_the_wait():
    probs = all_probs(1.0)
    q = {(c, t) for (c, t) in probs}
    for t in ("20271", "20272", "20274", "20281"):        # A 1 only runs again in 20282
        probs[("A 1", t)] = 0.0
    r = simulate(sim_world(), "M", set(), "20271", probs, S=20, seed=0)
    assert r["p_on_time"] == 0.0 and r["expected_delay"] >= 2 and q


def test_analog_draws_keep_the_marginal_probability():
    rng = np.random.default_rng(1)
    O = np.zeros((2, 8 * 4), bool)
    O[0, 3::4] = rng.random(8) < 0.5            # a Fall-only course, ran in about half of the 8 years
    O[1, :] = True
    pan = FakePanel(O, 8040)
    pan.courses = ["A 1", "B 2"]
    d = build_data_asof(world(), pan, {}, 8040 + 31, None)
    pl = Planner(d)
    grid = Grid(["A 1", "B 2"], [8040 + 32 + 3, 8040 + 40 + 3])    # two future Falls
    an = _Analog(pl, grid)
    P = np.array([[0.3, 0.8], [0.9, 0.9]])
    draws = np.mean([an.draw(rng, P) for _ in range(6000)], axis=0)
    assert np.allclose(draws, P, atol=0.03)


def _cells(years, rng, shift=0.0):
    import pandas as pd
    p = rng.random(400)
    y = rng.random(400) < np.clip(p + 0.1 + shift, 0, 1)
    return pd.DataFrame(dict(year=rng.choice(years, 400), start="20141", quarter="20182", p_main=p, y=y))


def test_recalibration_is_monotone_and_fit_on_validation_years_only():
    import pandas as pd
    from unitree.planner.risk_backtest import apply_recal, fit_recal
    rng = np.random.default_rng(0)
    val, test = _cells([2014, 2016], rng), _cells([2020, 2021], rng, shift=-0.5)
    iso = fit_recal(val)
    iso_mixed = fit_recal(pd.concat([val, test]))             # test years are filtered out by the function
    xs = np.linspace(0, 1, 101)
    assert np.array_equal(iso.predict(xs), iso_mixed.predict(xs))
    assert np.all(np.diff(iso.predict(xs)) >= -1e-12) and iso.predict(xs).min() >= 0 and iso.predict(xs).max() <= 1
    out = apply_recal(iso, {("A 1", "20271"): 0.2, ("B 2", "20271"): 0.9})
    assert out[("A 1", "20271")] <= out[("B 2", "20271")]


def test_recalibration_purges_cells_whose_outcome_is_after_validation():
    import pandas as pd
    from unitree.planner.risk_backtest import fit_recal
    rng = np.random.default_rng(1)
    val = _cells([2016, 2017], rng)
    late = val.copy()
    late["quarter"] = "20201"        # same start years, but the outcome quarter lies in the test era
    late["y"] = ~late["y"]
    xs = np.linspace(0, 1, 101)
    assert np.array_equal(fit_recal(val).predict(xs), fit_recal(pd.concat([val, late])).predict(xs))


def test_or_with_course_options_is_not_satisfied_by_free_text():
    from unitree.prereq.tree import satisfied
    tree = {"op": "OR", "args": [{"course": "A 1", "min_grade": None, "concurrent": False, "or_equivalent": False}, {"other": "consent of instructor"}]}
    assert not satisfied(tree, set())            # consent must not stand in for the course
    assert satisfied(tree, {"A 1"})
    assert satisfied({"op": "OR", "args": [{"other": "consent of instructor"}, {"other": "upper-division standing"}]}, set())  # only free text: unchanged
