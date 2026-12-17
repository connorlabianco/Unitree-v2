"""Backtest of the schedule-risk simulator (reports/schedule_risk.json).

Replay: for each start quarter (Fall and Winter; validation starts 2014-2018, test starts 2019-2022) and each major, with
two student archetypes (freshman: nothing completed; junior: every needed course below number 100 completed), rebuild
the planner as it would have looked at the cutoff (asof.build_data_asof from the GRADES-ONLY panel), generate the plan,
simulate it, and compare with the truth: the plan is followed against the actual graded offerings and replanned on them
(risk.realize). Only (major, start, archetype) triples in which every needed course had a graded offering in the 12
quarters before the start are used.
Cutoff (last observed quarter): Winter start -> previous Fall; Fall start -> same-year Winter (spring grades are not
out when fall classes are planned).
LIMITATION: the catalog, prerequisite trees, major requirements and unit values are TODAY's, applied to the past.
Schedule risk speaks about offering patterns only; nothing here estimates the chance of graduating."""
from __future__ import annotations

import json
import multiprocessing as mp
import sys
import time

import numpy as np
import pandas as pd
from sqlalchemy import create_engine, text

from .. import config as C
from ..ids import index_to_code, level_of, quarter_index, split_id
from .asof import build_data_asof, hist_asof
from .plan import Planner, load_data
from .risk import NOTE, WINDOW, Grid, delay_of, plan_cells, plan_is_complete, planned_last, realize, regular_quarters, relevant_courses, rq, simulate_paths

VAL_YEARS, TEST_YEARS = range(2014, 2019), range(2019, 2023)
LAPLACE_N = 4        # default window only if tune_laplace_n has not run (run() always tunes it on validation)
POP_Q = 16           # population window, as in the offering model
MODEL_H = 12
LOOKBACK_NEEDED = 12
MIN_PAIRS, MIN_TEST_STARTS, MIN_SLIP_RATE = 150, 8, 0.05
B_BOOT = 2000
G: dict = {}         # shared state for forked workers


def cutoff_for(start_idx: int) -> int:
    return start_idx - 3 if start_idx % 4 == 3 else start_idx - 1


def laplace_arrays(panel, cutoff: int, n: int | None = None) -> tuple[np.ndarray, np.ndarray]:
    """(pop_mask, p[qt, course]) with p = (k+1)/(m+2) over the last m<=n same-quarter occurrences observed by the cutoff."""
    n = n or G.get("laplace_n", LAPLACE_N)
    Tc = panel.col(cutoff)
    pop = panel.O[:, max(0, Tc - POP_Q + 1): Tc + 1].any(1)
    p = np.zeros((4, panel.O.shape[0]))
    for qt in range(4):
        cols = [j for j in range(Tc, -1, -1) if (panel.idx0 + j) % 4 == qt][:n]
        if cols:
            p[qt] = (panel.O[:, cols].sum(1) + 1) / (len(cols) + 2)
    return pop, p


def laplace_probs(panel, cutoff: int, targets: list[int], n: int | None = None) -> dict:
    pop, p = laplace_arrays(panel, cutoff, n)
    ids = np.nonzero(pop)[0]
    return {(panel.courses[i], index_to_code(t)): float(p[t % 4, i]) for t in targets for i in ids}


def tune_laplace_n(panel) -> dict:
    """Pick the window n of the Laplace baseline by mean log loss on VALIDATION targets only (2014-2018, h=1..4, every
    Winter and Fall cutoff), the same recipe the offering model uses. Test quarters are never looked at."""
    lo, hi = min(VAL_YEARS) * 4, max(VAL_YEARS) * 4 + 3
    res = {}
    for n in (1, 2, 3, 4, 5, 6, 8):
        tot, cnt = 0.0, 0
        for cut in range(lo - 1, hi):
            if cut % 4 not in (0, 3):
                continue
            pop, p = laplace_arrays(panel, cut, n)
            for t in regular_quarters(cut + 1, cut + 4):
                if not lo <= t <= hi:
                    continue
                y = panel.O[pop, panel.col(t)]
                pp = np.clip(p[t % 4, pop], 1e-3, 1 - 1e-3)
                tot += float(-(y * np.log(pp) + (1 - y) * np.log(1 - pp)).sum())
                cnt += int(pop.sum())
        res[n] = tot / cnt
    return dict(chosen=min(res, key=res.get), log_loss_by_n={str(k): round(v, 5) for k, v in res.items()})


def model_probs(tab: pd.DataFrame | None, cutoff: int) -> tuple[dict | None, str | None]:
    """Offering probabilities for this cutoff: p_model, falling back per row to p_freq. (None, None) when absent."""
    if tab is None:
        return None, None
    sub = tab[tab.cutoff_code == index_to_code(cutoff)]
    if not len(sub):
        return None, None
    p = sub.p_model.where(sub.p_model.notna(), sub.p_freq)
    use_model = bool(sub.p_model.notna().any())
    return {(c, q): float(v) for c, q, v in zip(sub.course_id, sub.quarter_code, p) if pd.notna(v)}, ("p_model" if use_model else "p_freq")


def archetypes(plan_fresh: dict) -> dict:
    cs = {c for c, _ in plan_cells(plan_fresh)}
    lower = {c for c in cs if (level_of(split_id(c)[1]) or 0) < 100}
    out = {"freshman": set()}
    if lower:
        out["junior"] = lower
    return out


def fit_recal(cells: pd.DataFrame, years=VAL_YEARS):
    """Monotone (isotonic) map P(offered) -> observed frequency, fit on planner-PLACED cells of the given start years only
    (validation years by default; asserted so test cells can never enter)."""
    from sklearn.isotonic import IsotonicRegression
    c = cells[cells.year.isin(list(years))]
    # purge: a validation start's cells run up to 12 quarters ahead, so drop any whose outcome quarter falls after the last
    # validation quarter (otherwise the map would be fit on outcomes observed during the test era)
    c = c[c.quarter.astype(int) <= max(years) * 10 + 4]
    if not len(c):
        return None
    return IsotonicRegression(y_min=0.0, y_max=1.0, increasing=True, out_of_bounds="clip").fit(c.p_main.values, c.y.values.astype(float))


def apply_recal(iso, probs: dict) -> dict:
    if iso is None or not probs:
        return dict(probs)
    ks = list(probs)
    return dict(zip(ks, np.clip(iso.predict(np.fromiter(probs.values(), float, len(ks))), 0.0, 1.0).tolist()))


def apply_recal_vec(iso, p: np.ndarray) -> np.ndarray:
    return np.clip(iso.predict(p), 0.0, 1.0) if iso is not None else p


def loso_maps(cells: pd.DataFrame, start_idxs: list[int]) -> dict:
    """Cross-fitting by start quarter: each validation start gets the map fit on the OTHER validation starts."""
    return {s: fit_recal(cells[cells.start != index_to_code(s)]) for s in start_idxs}


def run_start(args) -> dict:
    sidx, S, schemes, *rest = args
    recal = rest[0] if rest else None   # dict(maps={start_idx: iso}, scheme=..., only=bool)
    g = G
    base, panel, tab, end_idx = g["base"], g["panel"], g["tab"], g["end_idx"]
    cutoff = cutoff_for(sidx)
    start = index_to_code(sidx)
    targets = regular_quarters(cutoff + 1, end_idx)
    lap_full = laplace_probs(panel, cutoff, targets)
    mp_, src_col = model_probs(tab, cutoff)
    source = src_col or "laplace_computed_from_panel"
    if mp_ is not None:
        main_full = {**lap_full, **{k: v for k, v in mp_.items() if quarter_index(k[1]) - cutoff <= MODEL_H}}
        plan_probs = mp_
    else:
        main_full = lap_full
        plan_probs = {k: v for k, v in lap_full.items() if quarter_index(k[1]) - cutoff <= MODEL_H}
    d = build_data_asof(base, panel, plan_probs, cutoff, None)
    pl = Planner(d)
    pairs, cells, counters = [], {}, dict(triples=0, no_complete_plan=0, not_in_12q=0, beyond_data=0, no_junior=0)
    hist_rows = np.array([panel.col(t) for t in range(sidx - LOOKBACK_NEEDED, sidx) if 0 <= panel.col(t) <= panel.col(cutoff)])
    row_of = {c: i for i, c in enumerate(panel.courses)}
    for major, m in base.majors.items():
        if m["status"] == "failed":
            continue
        fresh = pl.generate(major, set(), start=start, horizon=20)
        if planned_last(fresh) is None or not plan_is_complete(d, fresh, set()):
            counters["triples"] += 1
            counters["no_complete_plan"] += 1
            continue
        for arch, completed in archetypes(fresh).items():
            plan = fresh if arch == "freshman" else pl.generate(major, completed, start=start, horizon=20)
            counters["triples"] += 1
            last = planned_last(plan)
            if last is None or not plan_is_complete(d, plan, completed):
                counters["no_complete_plan"] += 1
                continue
            needed = {c for c, _ in plan_cells(plan)}
            if not all(c in row_of and panel.O[row_of[c], hist_rows].any() for c in needed):
                counters["not_in_12q"] += 1
                continue
            if last > end_idx:
                counters["beyond_data"] += 1
                continue
            # truth: follow the plan against the actual graded offerings, replanning on them
            courses = sorted(relevant_courses(pl, major) | needed)
            grid = Grid(courses, regular_quarters(sidx, end_idx))
            Rt = np.zeros((len(courses), len(grid.quarters)), bool)
            for i, c in enumerate(courses):
                if c in row_of:
                    Rt[i] = panel.O[row_of[c], [panel.col(t) for t in grid.quarters]]
            res = realize(pl, major, completed, plan, grid, Rt, end_idx, 18, False)
            dl, fin = delay_of(res, end_idx)
            row = dict(start=start, start_idx=sidx, year=sidx // 4, archetype=arch, major=major, n_courses=len(needed),
                       planned_last=index_to_code(last), planned_last_rq=rq(last), truth_delay=dl, truth_finished=bool(fin),
                       truth_slip=bool(dl >= 1), truth_finish_rq=rq(res["finish"]) if fin else None)
            methods = [("main_" + s, main_full, s) for s in schemes] + [("hist", {}, "independent")] + \
                ([] if mp_ is None else [("laplace", lap_full, "independent")])
            if recal:
                rec = ("main_recal", apply_recal(recal["maps"][sidx], main_full), recal["scheme"])
                methods = [rec] if recal["only"] else methods + [rec]
            for name, probs, scheme in methods:
                r = simulate_paths(pl, major, completed, start, probs, S=S, scheme=scheme, seed=0, end_idx=end_idx, plan0=plan)
                dls, fins = r["delays"], r["finish"]
                frq = np.array([rq(int(f)) if f >= 0 else rq(end_idx) + 1.0 for f in fins])
                lo, hi = float(np.quantile(frq, 0.1, method="lower")), float(np.quantile(frq, 0.9, method="higher"))
                row.update({f"p_{name}": float(np.mean(dls >= 1)), f"ed_{name}": float(dls.mean()), f"lo_{name}": lo, f"hi_{name}": hi})
                if name == "hist":
                    row["replan_share_hist"] = r["n_replans"] / S
            if mp_ is None and not (recal and recal["only"]):   # no separate model: the Laplace frequencies ARE the main probabilities
                for k in ("p", "ed", "lo", "hi"):
                    row[f"{k}_laplace"] = row[f"{k}_main_{schemes[0]}"]
            pairs.append(row)
            for c, t in plan_cells(plan):
                key = (sidx, c, t)
                if key not in cells:
                    qy = t % 4
                    i = row_of[c]
                    p_h = hist_asof_cache(g, panel, cutoff).get((c, qy + 1), 0.0)
                    cells[key] = dict(start=start, year=sidx // 4, course=c, quarter=index_to_code(t), h=t - cutoff,
                                      y=bool(panel.O[i, panel.col(t)]), p_main=main_full.get((c, index_to_code(t)), 0.0),
                                      p_laplace=lap_full.get((c, index_to_code(t)), 0.0), p_hist=p_h, hist_rule_yes=p_h >= 1 / 3 - 1e-9)
    return dict(start=start, sidx=sidx, pairs=pairs, cells=list(cells.values()), counters=counters, source=source)


def hist_asof_cache(g, panel, cutoff):
    c = g.setdefault("hist_cache", {})
    if cutoff not in c:
        c[cutoff] = hist_asof(panel, cutoff)
    return c[cutoff]


def boot_by_start(df: pd.DataFrame, value: np.ndarray, rng: np.random.Generator, b: int = B_BOOT) -> list[float]:
    """95% CI of mean(value) when whole START QUARTERS are resampled (the independent unit)."""
    g = pd.DataFrame({"s": df.start.values, "v": value}).groupby("s").v.agg(["sum", "count"])
    if len(g) < 2:
        return [float("nan"), float("nan")]
    pick = rng.integers(0, len(g), (b, len(g)))
    s, n = g["sum"].values[pick].sum(1), g["count"].values[pick].sum(1)
    return [float(np.percentile(s / n, 2.5)), float(np.percentile(s / n, 97.5))]


def mean_ci(df, value, rng) -> dict:
    v = np.asarray(value, float)
    return dict(value=float(v.mean()) if len(v) else None, ci95=boot_by_start(df, v, rng) if len(v) else None, n=int(len(v)))


def reliability(p, y, edges) -> dict:
    p, y = np.asarray(p, float), np.asarray(y, float)
    b = np.clip(np.digitize(p, edges[1:-1], right=False), 0, len(edges) - 2)
    bins = []
    for k in range(len(edges) - 1):
        m = b == k
        if m.any():
            bins.append(dict(lo=edges[k], hi=edges[k + 1], n=int(m.sum()), mean_pred=float(p[m].mean()), observed=float(y[m].mean())))
    ece = float(sum(x["n"] * abs(x["mean_pred"] - x["observed"]) for x in bins) / max(len(p), 1))
    return dict(bins=bins, ece=ece)


SLIP_EDGES = [0, 0.1, 0.3, 0.5, 0.7, 1.0001]
OFF_EDGES = [0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0001]


def slip_metrics(df: pd.DataFrame, method: str, p: np.ndarray, ed: np.ndarray, lo: np.ndarray, hi: np.ndarray, rng) -> dict:
    y = df.truth_slip.values.astype(float)
    out = dict(brier=mean_ci(df, (p - y) ** 2, rng), reliability=reliability(p, y, SLIP_EDGES), mean_p_slip=float(p.mean()))
    f = df.truth_finished.values
    sub = df[f]
    if len(sub):
        out["mae_expected_delay"] = mean_ci(sub, np.abs(ed[f] - df.truth_delay.values[f]), rng)
        tr = df.truth_finish_rq.values[f].astype(float)
        out["coverage_80_finish_interval"] = mean_ci(sub, ((tr >= lo[f]) & (tr <= hi[f])).astype(float), rng)
        out["mean_interval_width_regular_quarters"] = float((hi[f] - lo[f]).mean())
    return out


def evaluate(df: pd.DataFrame, methods: dict, rng, base_val: pd.DataFrame | None, paired_main: str | None) -> dict:
    """methods: name -> (p, ed, lo, hi) arrays aligned with df rows."""
    res = {k: slip_metrics(df, k, *v, rng) for k, v in methods.items()}
    if paired_main:
        y = df.truth_slip.values.astype(float)
        pm = methods[paired_main][0]
        res["paired_brier_diff_main_minus"] = {}
        for k, v in methods.items():
            if k != paired_main:
                res["paired_brier_diff_main_minus"][k] = mean_ci(df, (pm - y) ** 2 - (v[0] - y) ** 2, rng)
    return res


def base_rate_arrays(df: pd.DataFrame, ref: pd.DataFrame, loo: bool) -> tuple:
    """Training-period base rate of slipping (and of delay, and the empirical finish-delay quantiles). With loo=True the
    start quarter itself is left out (used when scoring the validation period with validation data)."""
    out_p, out_e, out_lo, out_hi = (np.zeros(len(df)) for _ in range(4))
    for s in df.start.unique():
        r = ref[ref.start != s] if loo else ref
        m = (df.start == s).values
        dl = r.truth_delay.values
        out_p[m], out_e[m] = float((dl >= 1).mean()), float(dl.mean())
        out_lo[m] = df.planned_last_rq.values[m] + float(np.quantile(dl, 0.1, method="lower"))
        out_hi[m] = df.planned_last_rq.values[m] + float(np.quantile(dl, 0.9, method="higher"))
    return out_p, out_e, out_lo, out_hi


def course_metrics(cells: pd.DataFrame, rng) -> dict:
    out = {}
    y = cells.y.values.astype(float)
    for k in ("main", "laplace", "hist"):
        p = cells[f"p_{k}"].values
        out[k] = dict(brier=mean_ci(cells, (p - y) ** 2, rng), reliability=reliability(p, y, OFF_EDGES))
    rule = cells.hist_rule_yes.values
    out["old_history_rule"] = dict(
        precision_when_it_says_offered=mean_ci(cells[rule], y[rule], rng) if rule.any() else None,
        share_of_placed_cells_it_calls_offered=float(rule.mean()),
        note="the old rule (>=1 of the last 3 same-quarter occurrences) applied to the placed (course, quarter) cells")
    out["base_rate_offered"] = float(y.mean())
    out["n_cells"] = int(len(cells))
    return out


def coverage_end(panel) -> tuple[int, dict]:
    """Last regular quarter whose graded-course count is >= 85% of the mean of the same quarter type in the 3 years
    before (grade-record coverage drops in the latest quarters; truth beyond it would be unreliable)."""
    qc = panel.quarter_counts
    ok, ratio = [], {}
    for t in range(panel.idx1, panel.idx0 + 12, -1):
        if t % 4 == 2:
            continue
        ref = [qc.get(t - 4 * k, 0) for k in (1, 2, 3)]
        r = qc.get(t, 0) / max(np.mean(ref), 1)
        ratio[index_to_code(t)] = round(float(r), 3)
        if r >= 0.85:
            ok.append(t)
    return max(ok), dict(list(ratio.items())[:8])


def run(S: int = 200, quick: bool = False, procs: int = 2) -> dict:
    from ..models.offering import Panel
    t0 = time.time()
    eng = create_engine(C.DATABASE_URL)
    base = load_data(eng)
    panel = Panel(eng, "grades")
    with eng.connect() as cx:
        tab = (pd.read_sql(text("select cutoff_code, course_id, quarter_code, h, p_model, p_freq from offering_probs"), cx)
               if cx.execute(text("select to_regclass('public.offering_probs')")).scalar() else None)
    end_idx, cov = coverage_end(panel)
    lap = tune_laplace_n(panel)
    G.update(base=base, panel=panel, tab=tab, end_idx=end_idx, laplace_n=lap["chosen"])
    starts = [y * 4 + q for y in list(VAL_YEARS) + list(TEST_YEARS) for q in (0, 3)]
    if quick:
        starts = [y * 4 + q for y in (2015, 2016, 2019, 2020) for q in (0, 3)]
    ctx = mp.get_context("fork")
    schemes = ["independent", "analog"]
    # validation first (both schemes), test with the scheme chosen on validation only
    val_starts = [s for s in starts if s // 4 in VAL_YEARS]
    test_starts = [s for s in starts if s // 4 in TEST_YEARS]
    with ctx.Pool(procs) as pool:
        val_res = pool.map(run_start, [(s, S, schemes) for s in val_starts], chunksize=1)
    val = pd.DataFrame([r for x in val_res for r in x["pairs"]])
    rng = np.random.default_rng(1)
    y = val.truth_slip.values.astype(float)
    val_brier = {s: float(np.mean((val[f"p_main_{s}"].values - y) ** 2)) for s in schemes}
    chosen = min(val_brier, key=val_brier.get)
    cells = pd.DataFrame([r for x in val_res for r in x["cells"]])
    vmaps = loso_maps(cells, val_starts)                      # cross-fitted: a start never sees its own cells
    with ctx.Pool(procs) as pool:
        rec_res = pool.map(run_start, [(s, S, [chosen], dict(maps=vmaps, scheme=chosen, only=True)) for s in val_starts], chunksize=1)
    rec = pd.DataFrame([r for x in rec_res for r in x["pairs"]])[["start", "archetype", "major", "p_main_recal", "ed_main_recal", "lo_main_recal", "hi_main_recal"]]
    val = val.merge(rec, on=["start", "archetype", "major"], how="left", validate="1:1")
    iso_full = fit_recal(cells)                               # all validation cells -> applied to test
    val_brier_recal = float(np.mean((val.p_main_recal.values - y) ** 2))
    ship_recal = val_brier_recal < val_brier[chosen]
    if ship_recal:   # serving applies this same map (fit on validation placed cells only); knots are a derived aggregate, not raw data
        (C.REPORTS / "schedule_risk_recal.json").write_text(json.dumps(dict(
            x=[float(v) for v in iso_full.X_thresholds_], y=[float(v) for v in iso_full.y_thresholds_],
            fit_on="planner-placed cells of validation starts 2014-2018 whose outcome quarter is no later than Fall 2018", scheme=chosen), indent=1))
    with ctx.Pool(procs) as pool:
        test_res = pool.map(run_start, [(s, S, [chosen], dict(maps={t: iso_full for t in test_starts}, scheme=chosen, only=False))
                                        for s in test_starts], chunksize=1)
    test = pd.DataFrame([r for x in test_res for r in x["pairs"]])
    cells = pd.DataFrame([r for x in val_res + test_res for r in x["cells"]])
    sources = sorted({x["source"] for x in val_res + test_res})
    main_is_laplace = sources == ["laplace_computed_from_panel"]

    def arrays(df, name):
        return tuple(df[f"{k}_{name}"].values.astype(float) for k in ("p", "ed", "lo", "hi"))

    def static(df):
        z = np.zeros(len(df))
        return z, z, df.planned_last_rq.values.astype(float), df.planned_last_rq.values.astype(float)

    val_methods = {"main_independent": arrays(val, "main_independent"), "main_analog": arrays(val, "main_analog"),
                   "main_recalibrated_crossfit": arrays(val, "main_recal"),
                   "static_plan": static(val), "training_base_rate": base_rate_arrays(val, val, True),
                   "history_rule_mc": arrays(val, "hist"), "laplace_mc": arrays(val, "laplace")}
    test_methods = {"main": arrays(test, "main_recal" if ship_recal else f"main_{chosen}"),
                    "main_uncalibrated": arrays(test, f"main_{chosen}"), "main_recalibrated": arrays(test, "main_recal"),
                    "static_plan": static(test),
                    "training_base_rate": base_rate_arrays(test, val, False), "history_rule_mc": arrays(test, "hist"),
                    "laplace_mc": arrays(test, "laplace")}
    n_pairs, n_test_starts = len(val) + len(test), int(test.start.nunique()) if len(test) else 0
    static_rate = dict(validation=float(val.truth_slip.mean()), test=float(test.truth_slip.mean()) if len(test) else None,
                       all=float(pd.concat([val, test]).truth_slip.mean()))
    flags = []
    if n_pairs < MIN_PAIRS:
        flags.append(f"fewer than {MIN_PAIRS} eligible pairs ({n_pairs})")
    if n_test_starts < MIN_TEST_STARTS:
        flags.append(f"fewer than {MIN_TEST_STARTS} test start quarters ({n_test_starts})")
    if static_rate["test"] is None or static_rate["test"] < MIN_SLIP_RATE:
        flags.append(f"static-plan slip rate on test below {MIN_SLIP_RATE:.0%} ({static_rate['test']})")
    val_eval = evaluate(val, val_methods, rng, None, f"main_{chosen}")
    # cell-level effect of the map (validation: cross-fitted by start quarter; test: map fit on validation only)
    cell_cal = {}
    vc, tc = cells[cells.year.isin(list(VAL_YEARS))], cells[cells.year.isin(list(TEST_YEARS))]
    pv = np.concatenate([apply_recal_vec(vmaps[quarter_index(c)], g_.p_main.values) for c, g_ in vc.groupby("start")])
    yv_ = np.concatenate([g_.y.values for _, g_ in vc.groupby("start")]).astype(float)
    rv = np.concatenate([g_.p_main.values for _, g_ in vc.groupby("start")])
    for nm, raw, pc, yy in (("validation_crossfit", rv, pv, yv_), ("test", tc.p_main.values, apply_recal_vec(iso_full, tc.p_main.values), tc.y.values.astype(float))):
        cell_cal[nm] = dict(brier_uncalibrated=float(np.mean((raw - yy) ** 2)), brier_recalibrated=float(np.mean((pc - yy) ** 2)),
                            reliability_recalibrated=reliability(pc, yy, OFF_EDGES), n=int(len(yy)))
    test_eval = evaluate(test, test_methods, rng, None, "main") if len(test) else None
    if test_eval:
        worse = [k for k in ("static_plan", "training_base_rate", "history_rule_mc")
                 if not test_eval["paired_brier_diff_main_minus"][k]["ci95"][1] < 0]
        if worse:
            flags.append("test Brier of P(slip) is not clearly better than: " + ", ".join(worse)
                         + " (paired difference main minus baseline, bootstrap over start quarters, upper 95% limit >= 0)")
    other = "main_uncalibrated" if ship_recal else "main_recalibrated"
    other_paired = evaluate(test, test_methods, rng, None, other)["paired_brier_diff_main_minus"] if len(test) else None
    validated = not flags
    counters = pd.DataFrame([x["counters"] for x in val_res + test_res]).sum().to_dict()
    rep = dict(
        title="Schedule risk backtest (offering patterns only; not graduation risk)", note=NOTE,
        label_plan_risk="simulation, validated on the backtest below" if validated else "simulation, not validated",
        headline="P(slip) from the simulator" if validated else "planned course not offered + expected delay",
        reasons_not_validated=flags,
        limitation="Today's catalog, prerequisite trees, major requirements and unit values are applied to past quarters; "
                   "only the offering history and probabilities are as-of. Replanning assumes the student sees the realized schedule.",
        probability_source=dict(sources=sources, main_is_laplace_computed_here=main_is_laplace,
                                note=("offering_probs table not present: main = Laplace-smoothed same-quarter frequency (k+1)/(n+2), "
                                      f"n={lap['chosen']} last same-quarter occurrences (tuned on validation log loss), computed from the grades-only panel; "
                                      "the 'laplace_mc' baseline is then identical to main and no model comparison is possible")
                                if main_is_laplace else "offering_probs table read (p_model, falling back to p_freq); beyond h=12 Laplace frequencies"),
        design=dict(S=S, validation_start_years=[min(VAL_YEARS), max(VAL_YEARS)], test_start_years=[min(TEST_YEARS), max(TEST_YEARS)],
                    start_quarters="Winter and Fall", quick_mode=quick, archetypes=["freshman", "junior (all needed courses <100 completed)"],
                    truth_end_quarter=index_to_code(end_idx), truth_end_rule="last regular quarter with >=85% of the mean graded-course count of the same quarter in the 3 prior years",
                    coverage_ratio_latest_quarters=cov, offered_threshold=0.5, window_quarters=WINDOW,
                    cutoff_rule="Winter start: previous Fall; Fall start: same-year Winter", lookback_for_eligibility_quarters=LOOKBACK_NEEDED,
                    bootstrap="start quarters resampled with replacement", bootstrap_reps=B_BOOT),
        counts=dict(eligible_pairs=n_pairs, validation_pairs=int(len(val)), test_pairs=int(len(test)),
                    validation_starts=int(val.start.nunique()), test_starts=n_test_starts,
                    pairs_by_archetype=pd.concat([val, test]).archetype.value_counts().to_dict(),
                    distinct_majors=int(pd.concat([val, test]).major.nunique()), filters=counters,
                    truth_not_finished_in_window=int((~pd.concat([val, test]).truth_finished).sum()),
                    static_plan_slip_rate=static_rate, runtime_s=round(time.time() - t0, 1)),
        laplace_baseline=lap,
        scheme_selection=dict(validation_brier=val_brier, chosen=chosen, rule="lower validation Brier of P(slip); test never used"),
        recalibration=dict(
            pre_registered_rule="ship the isotonic-recalibrated probabilities as 'main' iff its cross-fitted (by start quarter) VALIDATION Brier of P(slip) is lower than the uncalibrated one; nothing is tuned on test",
            map_fit_on="planner-placed (start, course, quarter) cells of validation starts 2014-2018 only",
            validation_brier_uncalibrated=val_brier[chosen], validation_brier_recalibrated_crossfit=val_brier_recal, shipped_as_main=bool(ship_recal),
            map_breakpoints=None if iso_full is None else dict(p=[round(float(x), 4) for x in iso_full.X_thresholds_], observed=[round(float(x), 4) for x in iso_full.y_thresholds_]),
            cell_level=cell_cal, test_paired_brier_diff_of_the_variant_not_shipped_minus=dict(variant=other, vs=other_paired)),
        validation=val_eval, test=test_eval,
        caveats=["Truth is the graded offerings only: classes with fewer than 5 graded students never appear, so a course that "
                 "really ran can look 'not offered'. That inflates observed slips and per-course misses.",
                 "Independent draws compound per-course miscalibration over ~10-30 placed courses, and real cancellations are "
                 "correlated (see the 'analog' scheme, chosen or not on validation).",
                 "Replanning assumes the student sees the realized schedule; delays are floored at 0.",
                 "Pairs share courses and majors; the bootstrap resamples start quarters, the only independent unit."],
        per_course_offering=dict(validation_and_test=course_metrics(cells, rng),
                                 test_only=course_metrics(cells[cells.year.isin(list(TEST_YEARS))], rng)),
    )
    (C.REPORTS / "schedule_risk.json").write_text(json.dumps(rep, indent=1, default=float))
    return rep


if __name__ == "__main__":
    S = int(sys.argv[sys.argv.index("--S") + 1]) if "--S" in sys.argv else 200
    r = run(S=S, quick="--quick" in sys.argv)
    print(json.dumps({k: r[k] for k in ("label_plan_risk", "headline", "reasons_not_validated", "counts", "scheme_selection")}, indent=1, default=float))
