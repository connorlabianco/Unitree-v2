"""SCHEDULE RISK simulator.

Question answered: given the course-offering pattern, how likely is it that a planned course is not offered when the
plan needs it, and by how many regular quarters does that push the last planned quarter back?
It looks at offering patterns ONLY. It does not model grades, passing, prerequisites failed, student choices, transfers,
unit petitions, waitlists or enrollment limits, and it does NOT estimate the chance of graduating.

Procedure (one simulation): draw every future (course, quarter) offering, take the planned courses that actually run,
and when a planned course is missing at its planned quarter REPLAN with Planner.generate() on the realized schedule
(the replanning student knows the realized future schedule: optimistic, so delays are lower bounds on a student who
learns schedules late). delay = max(0, realized last quarter - planned last quarter), counted in regular quarters (no
summer); finishing early after a replan earns no credit.
If no valid plan exists inside the window the run is 'not finished' (delay capped at the window) and counts as a slip.

Schemes
  independent  each (course, quarter) ~ Bernoulli(p), independent.
  analog       per subject and calendar year one past year (of the last 8 complete years in the as-of history) is
               borrowed; each course's offering follows that year's actual same-quarter outcome, rank-recalibrated so
               the marginal stays p: u = U*phat if it ran that year else phat+(1-phat)*U, offered iff u < p, with phat the
               course's own same-quarter frequency. Subject-wide shocks (a department cutting classes) and within-year
               rotation are kept; cross-year rotation (every other year) is not. Needs Data.analog (asof.py)."""
from __future__ import annotations

import dataclasses

import numpy as np

from ..ids import index_to_code, quarter_index
from .plan import Planner, validate_plan

NOTE = ("SCHEDULE RISK: based on offering patterns only. It is not a probability of graduating and ignores grades, "
        "prerequisite failures, enrollment limits and everything else that is not a course-offering pattern.")
RQ = {0: 0.0, 1: 1.0, 2: 1.5, 3: 2.0}   # position of a quarter inside its calendar year, summer between spring and fall
ANALOG_YEARS = 8
WINDOW = 32   # quarters after the start in which replanning may place courses


def rq(idx: int) -> float:
    """Regular-quarter counter: winter/spring/fall advance by 1, summer sits halfway (it is not used by default)."""
    return (idx // 4) * 3 + RQ[idx % 4]


def regular_quarters(start_idx: int, end_idx: int, summer: bool = False) -> list[int]:
    return [t for t in range(start_idx, end_idx + 1) if summer or t % 4 != 2]


def _walk_req(t: dict, out: set) -> None:
    ty = t["type"]
    if ty == "all_of":
        for k in t["items"]:
            _walk_req(k, out)
    elif ty == "slots":
        for s in t["slots"]:
            out.update(s)
    elif ty == "choose":
        out.update(t["pool"])
    elif ty == "any_of":
        for o in t["options"]:
            _walk_req(o, out)


def relevant_courses(planner: Planner, major: str) -> set:
    """Courses a plan for this major could use: everything named in the requirement tree and its prerequisite closure."""
    cache = planner.__dict__.setdefault("_rel_cache", {})
    if major in cache:
        return cache[major]
    base: set = set()
    _walk_req(planner.d.majors[major]["tree"], base)
    out, todo = set(), [c for c in base if c in planner.d.known]
    while todo:
        c = todo.pop()
        if c in out:
            continue
        out.add(c)
        todo += [x for x in planner._refs(c) if x in planner.d.known and x not in out]
    cache[major] = out
    return out


class Grid:
    """Courses x quarters index used by one simulation."""

    def __init__(self, courses: list[str], quarters: list[int]):
        self.courses, self.quarters = courses, quarters
        self.row = {c: i for i, c in enumerate(courses)}
        self.col = {t: j for j, t in enumerate(quarters)}
        self.codes = [index_to_code(t) for t in quarters]


def prob_matrix(planner: Planner, grid: Grid, probs: dict) -> np.ndarray:
    """P(offered) per (course, quarter). A quarter that appears in `probs` is a modelled quarter: absent courses get 0
    (as in offered()). A quarter with no modelled entries falls back to the same-quarter history share the UI shows."""
    d = planner.d
    modelled = {k[1] for k in probs}
    P = np.zeros((len(grid.courses), len(grid.quarters)))
    for j, t in enumerate(grid.quarters):
        code, qy = grid.codes[j], t % 4 + 1
        for i, c in enumerate(grid.courses):
            if code in modelled:
                P[i, j] = probs.get((c, code), 0.0)
            else:
                P[i, j] = d.hist.get((c, qy), 0.0)
    return P


class _Analog:
    def __init__(self, planner: Planner, grid: Grid, cutoff_note: str = ""):
        a = planner.d.analog
        if a is None:
            raise ValueError("scheme='analog' needs Data.analog (build the Data with asof.build_data_asof)")
        O, idx0, cutoff = a["O"], a["idx0"], a["cutoff"]
        arow = {c: i for i, c in enumerate(a["courses"])}
        years = [y for y in range(idx0 // 4 + 1, cutoff // 4 + 1) if y * 4 + 3 <= cutoff and y * 4 >= idx0]
        self.pool = years[-ANALOG_YEARS:]
        self.ok = len(self.pool) >= 2
        nC, npool = len(grid.courses), max(len(self.pool), 1)
        self.A = np.full((nC + 1, 4, npool), np.nan)    # last row: dummy, always nan
        self.phat = np.full((nC + 1, 4), np.nan)
        if self.ok:
            for i, c in enumerate(grid.courses):
                r = arow.get(c)
                if r is None or not O[r].any():
                    continue
                f = int(np.argmax(O[r])) + idx0   # first graded offering
                for qt in (0, 1, 3):
                    for k, y in enumerate(self.pool):
                        t = y * 4 + qt
                        if t >= f and t - idx0 < O.shape[1]:
                            self.A[i, qt, k] = float(O[r, t - idx0])
                    v = self.A[i, qt]
                    if np.sum(~np.isnan(v)) >= 2:
                        self.phat[i, qt] = np.nanmean(v)
        subj = sorted({c.rpartition(" ")[0] for c in grid.courses})
        sid = {s: i for i, s in enumerate(subj)}
        self.sidx = np.array([sid[c.rpartition(" ")[0]] for c in grid.courses])
        self.nsubj = len(subj)
        y0 = grid.quarters[0] // 4
        self.ycol = np.array([t // 4 - y0 for t in grid.quarters])
        self.nyears = int(self.ycol.max()) + 1
        self.qtcol = np.array([t % 4 for t in grid.quarters])
        self.crow = np.arange(nC)

    def draw(self, rng: np.random.Generator, P: np.ndarray) -> np.ndarray:
        nC, nQ = P.shape
        Ur = rng.random((nC, nQ))
        if not self.ok:
            return Ur < P
        V = rng.random((self.nsubj, self.nyears))
        npool = len(self.pool)
        yi = np.minimum((V[self.sidx[:, None], self.ycol[None, :]] * npool).astype(int), npool - 1)
        A = self.A[self.crow[:, None], self.qtcol[None, :], yi]
        ph = self.phat[self.crow[:, None], self.qtcol[None, :]]
        u = np.where(np.isnan(A) | np.isnan(ph), Ur, np.where(A == 1, Ur * ph, ph + (1 - ph) * Ur))
        return u < P


def plan_cells(plan: dict) -> list[tuple[str, int]]:
    return [(c["course_id"], quarter_index(q["quarter"])) for q in plan["quarters"] for c in q["courses"]]


def plan_is_complete(d, plan: dict, completed: set) -> bool:
    """Every needed course placed AND every supported requirement covered (generate() silently drops a requirement it
    cannot schedule, so 'nothing unplaced' alone is not enough)."""
    return not plan["unplaced"] and bool(validate_plan(d, plan, completed)["valid"])


def planned_last(plan: dict) -> int | None:
    qs = [quarter_index(q["quarter"]) for q in plan["quarters"] if q["courses"]]
    return max(qs) if qs else None


def realized_data(d, grid: Grid, R: np.ndarray, from_idx: int):
    """Data in which the schedule from `from_idx` on is exactly the realized one (probability 1 or absent)."""
    j0 = grid.col[from_idx]
    ii, jj = np.nonzero(R[:, j0:])
    prob = {(grid.courses[i], grid.codes[j0 + j]): 1.0 for i, j in zip(ii.tolist(), jj.tolist())}
    return dataclasses.replace(d, pred={}, prob=prob, pred_quarters=set(grid.codes[j0:]), hist={}, new_courses=set(),
                               published_quarter=None, published=set())


def realize(planner: Planner, major: str, completed: set, plan0: dict, grid: Grid, R: np.ndarray, end_idx: int,
            max_units: float, summer: bool, want_miss: bool = False) -> dict:
    """Follow plan0 against realized schedule R; replan at the first planned course that does not run.
    Returns finish (quarter index or None if no valid plan finishes by end_idx), planned_last, first_miss."""
    pl = planned_last(plan0)
    have = set(completed)
    for qd in plan0["quarters"]:
        q = qd["quarter"]
        t = quarter_index(q)
        names = [c["course_id"] for c in qd["courses"]]
        missing = [c for c in names if not R[grid.row[c], grid.col[t]]]
        if missing:
            d2 = realized_data(planner.d, grid, R, t)
            p2 = Planner(d2)
            p2._refs_cache = planner._refs_cache
            plan1 = p2.generate(major, have, max_units=max_units, start=q, horizon=end_idx - t + 1, summer=summer)
            fin = None if not plan_is_complete(d2, plan1, have) else (planned_last(plan1) if planned_last(plan1) is not None else t)
            return dict(finish=fin, planned_last=pl, replanned=True, first_miss=(q, missing) if want_miss else None)
        have |= set(names)
    return dict(finish=pl, planned_last=pl, replanned=False, first_miss=None)


def delay_of(res: dict, end_idx: int) -> tuple[float, bool]:
    """(delay in regular quarters, finished). Unfinished runs are capped at the window and count as slips."""
    pl = res["planned_last"]
    if res["finish"] is None:
        return rq(end_idx) - rq(pl) + 1.0, False
    return max(0.0, rq(res["finish"]) - rq(pl)), True   # finishing earlier than planned earns no credit


def _or_courses(n, c, out):
    if "op" in n:
        if n["op"] == "OR":
            direct = [a["course"] for a in n["args"] if "course" in a]
            if c in direct:
                out.update(x for x in direct if x != c)
        for a in n["args"]:
            _or_courses(a, c, out)


def _groups_for(t: dict, c: str, out: list) -> None:
    ty = t["type"]
    if ty == "all_of":
        for k in t["items"]:
            _groups_for(k, c, out)
    elif ty == "slots":
        for s in t["slots"]:
            if c in s and len(s) > 1:
                out.append(("slot", t.get("name", "") or "", [x for x in s if x != c]))
    elif ty == "choose":
        if c in t["pool"]:
            out.append(("choose", (t.get("name") or "").strip(), [x for x in t["pool"] if x != c]))
    elif ty == "any_of":
        for o in t["options"]:
            _groups_for(o, c, out)


def backups(planner: Planner, major: str, plan0: dict, completed: set, grid: Grid, P: np.ndarray, top: int = 6) -> list:
    """For each planned course: the other members of its slot / choose-pool (and OR alternatives in the prerequisites of
    other planned courses), each with P(offered in the planned quarter) and P(offered at least once in the 4 regular
    quarters from then, independence approximation). Alternatives already completed or already planned are marked."""
    d = planner.d
    placed = {c for c, _ in plan_cells(plan0)}
    out = []
    for c, t in plan_cells(plan0):
        groups: list = []
        _groups_for(d.majors[major]["tree"], c, groups)
        for x in placed | set(completed):
            if x != c and d.trees.get(x):
                alts: set = set()
                _or_courses(d.trees[x], c, alts)
                if alts:
                    groups.append(("prerequisite_or", f"prerequisite of {x}", sorted(alts)))
        for kind, name, alts in groups:
            rows = []
            for a in alts:
                if a not in grid.row or a not in d.known:
                    continue
                i = grid.row[a]
                js = [grid.col[x] for x in regular_quarters(t, t + 6) if x in grid.col][:4]
                p0 = float(P[i, grid.col[t]]) if t in grid.col else None
                pa = float(1 - np.prod(1 - P[i, js])) if js else None
                rows.append(dict(course=a, p_planned_quarter=None if p0 is None else round(p0, 3),
                                 p_any_of_next_4_quarters=None if pa is None else round(pa, 3),
                                 already_completed=a in completed, already_planned=a in placed))
            rows.sort(key=lambda r: -(r["p_planned_quarter"] or 0))
            if rows:
                out.append(dict(course=c, quarter=index_to_code(t), kind=kind, pool=name, alternatives=rows[:top]))
    return out


def simulate_paths(planner: Planner, major: str, completed: set, start: str, probs: dict, S: int = 1000,
                   scheme: str = "independent", seed: int = 0, max_units: float = 18, summer: bool = False,
                   horizon: int = 20, end_idx: int | None = None, plan0: dict | None = None,
                   attribute: bool = False) -> dict:
    """All simulation output at path level (used by simulate() and by the backtest)."""
    assert scheme in ("independent", "analog")
    d = planner.d
    sidx = quarter_index(start)
    end_idx = sidx + WINDOW if end_idx is None else end_idx
    plan0 = plan0 or planner.generate(major, set(completed), max_units=max_units, start=start, horizon=horizon, summer=summer)
    pl = planned_last(plan0)
    out = dict(plan=plan0, planned_last=pl, end_idx=end_idx)
    if pl is None or not plan_is_complete(d, plan0, completed):
        return dict(out, delays=None, finish=None, feasible_plan=False, blocked=sorted(plan0["unplaced"]))
    cells = plan_cells(plan0)
    forced = {c for c, _ in cells if c in d.new_courses}   # no history at all: assumed offered, not randomised
    courses = sorted(relevant_courses(planner, major) | {c for c, _ in cells})
    grid = Grid(courses, regular_quarters(sidx, end_idx, summer))
    P = prob_matrix(planner, grid, probs)
    for c in forced:
        P[grid.row[c], :] = 1.0
    planned = {x for x, _ in cells}
    keep = [i for i, c in enumerate(courses) if P[i].max() > 0 or c in planned]
    if len(keep) < len(courses):   # rows with no chance of ever being offered cannot matter
        grid = Grid([courses[i] for i in keep], grid.quarters)
        P = P[keep]
    rng = np.random.default_rng(seed)
    an = _Analog(planner, grid) if scheme == "analog" else None
    crow = np.array([grid.row[c] for c, _ in cells])
    ccol = np.array([grid.col[t] for _, t in cells])
    delays = np.zeros(S)
    finished = np.ones(S, bool)
    fin_idx = np.full(S, -1)
    miss_count: dict = {}
    n_replans = 0
    for s in range(S):
        R = an.draw(rng, P) if an else rng.random(P.shape) < P
        for c in forced:
            R[grid.row[c], :] = True
        if R[crow, ccol].all():
            delays[s], fin_idx[s] = 0.0, pl
            continue
        res = realize(planner, major, completed, plan0, grid, R, end_idx, max_units, summer, want_miss=attribute)
        n_replans += 1
        delays[s], finished[s] = delay_of(res, end_idx)
        fin_idx[s] = -1 if res["finish"] is None else res["finish"]
        if attribute and delays[s] > 0:
            q, missing = res["first_miss"]
            t = quarter_index(q)
            for c in missing:
                R2 = R.copy()
                R2[grid.row[c], grid.col[t]] = True
                r2 = realize(planner, major, completed, plan0, grid, R2, end_idx, max_units, summer)
                dl, fin = delay_of(r2, end_idx)
                if fin and dl <= 0:
                    miss_count[(c, q)] = miss_count.get((c, q), 0) + 1
    return dict(out, delays=delays, finished=finished, finish=fin_idx, grid=grid, P=P, n_replans=n_replans,
                miss_count=miss_count, forced=sorted(forced), feasible_plan=True)


def finish_quantile_interval(finish_rq: np.ndarray, level: float = 0.8) -> tuple[float, float]:
    lo, hi = (1 - level) / 2, 1 - (1 - level) / 2
    return float(np.quantile(finish_rq, lo, method="lower")), float(np.quantile(finish_rq, hi, method="higher"))


def simulate(planner: Planner, major: str, completed: set, start: str, probs: dict, S: int = 1000,
             scheme: str = "independent", seed: int = 0, **kw) -> dict:
    """Schedule-risk summary for the plan generated for (major, completed, start). `probs`: (course, quarter code) ->
    P(offered). Courses with no schedule history at all (Data.new_courses) are assumed offered and not randomised; they
    are counted in n_excluded_courses. fragile = planned (course, quarter) whose absence, restored alone, removes the delay,
    as a share of all S simulations. Extra keywords: max_units, summer, horizon, end_idx, plan0, attribute (default True)."""
    kw.setdefault("attribute", True)
    r = simulate_paths(planner, major, completed, start, probs, S, scheme, seed, **kw)
    base = dict(scheme=scheme, S=S, seed=seed, note=NOTE, start=start, major_id=major)
    if r["delays"] is None:
        return dict(base, p_on_time=None, finish_dist={}, expected_delay=None, fragile=[], backups=[],
                    n_excluded_courses=0, infeasible_plan=True, blocked_courses=r["blocked"],
                    label="no complete plan exists, so there is nothing to simulate")
    dl, fin = r["delays"], r["finish"]
    pl = r["planned_last"]
    dist: dict = {}
    for f in fin:
        k = index_to_code(int(f)) if f >= 0 else "not_finished_in_window"
        dist[k] = dist.get(k, 0) + 1
    P = r["P"]
    return dict(base, planned_last_quarter=index_to_code(pl),
                p_on_time=float(np.mean(dl <= 0)), p_slip=float(np.mean(dl >= 1)),
                finish_dist={k: v / S for k, v in sorted(dist.items())},
                delay_dist={str(k): float(np.mean(dl == k)) for k in sorted(set(dl.tolist()))},
                expected_delay=float(dl.mean()), p_not_finished_in_window=float(np.mean(~r["finished"])),
                fragile=sorted(((c, q, v / S) for (c, q), v in r["miss_count"].items()), key=lambda x: -x[2])[:8],
                backups=backups(planner, major, r["plan"], completed, r["grid"], P),
                n_excluded_courses=len(r["forced"]), excluded_courses=r["forced"],
                replan_share=r["n_replans"] / S,
                plan_valid=validate_plan(planner.d, r["plan"], completed)["valid"])
