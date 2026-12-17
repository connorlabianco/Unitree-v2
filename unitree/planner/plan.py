"""Quarter-by-quarter plan generation + independent validation.

Generation
  1. Expand the major's requirement tree into a set of NEEDED courses given what is completed
     (cheapest alternative = fewest additional courses once prerequisites are included).
  2. Add prerequisites recursively (AND: all, OR: cheapest option, concurrent allowed where stated).
  3. Greedy list scheduling over quarters: a course is eligible when its prerequisite tree is satisfied
     by completed + earlier quarters (+ same-quarter for 'may be taken concurrently'), it is offered
     that quarter, and it fits the unit cap. Priority = longest remaining dependency chain
     (critical path), then course number (stable).
Offering source per quarter: the published schedule; else the new-course assumption; else the offering
probability (Data.prob, next 4 quarters) thresholded at PROB_THRESHOLD = 0.5 (fixed, not tuned);
beyond that, the course is assumed offered if it ran in at least 1 of the 3 most recent occurrences of that
quarter-of-year (optimistic, so plans stay feasible; the probability is shown per course). Both are recorded on every placed course.
The schedule-risk simulator (risk.py) measures how often such a plan breaks; it speaks only about offering patterns.

Validation (separate code path, trusts nothing the generator decided)
  prereqs satisfied, unit caps respected, every SUPPORTED major requirement covered.
  Unsupported requirement nodes (elective pools the catalog does not enumerate) are reported, not hidden."""
from __future__ import annotations

import json
from dataclasses import dataclass, field

import pandas as pd
from sqlalchemy import create_engine, text

from .. import config as C
from ..ids import index_to_code, quarter_index
from ..prereq.tree import Node, clean_text, course_ids, satisfied

PROB_THRESHOLD = 0.5  # fixed decision threshold for "offered", not tuned
DEFAULT_UNITS = 4.0  # used only when the catalog has no unit value; every use is reported
INF = 10 ** 6


@dataclass
class Data:
    units: dict[str, float]
    trees: dict[str, Node]
    pred: dict[tuple[str, str], tuple[float, bool]]
    hist: dict[tuple[str, int], float]   # (course, quarter-of-year) -> share of last 3 years offered
    known: set[str]
    majors: dict[str, dict]
    meta: dict[str, dict]
    pred_quarters: set[str] = field(default_factory=set)
    catalog: set[str] = field(default_factory=set)  # courses present in the current catalog
    published_quarter: str | None = None   # latest quarter whose UCSB schedule is published (API)
    published: set[str] = field(default_factory=set)  # courses on that published schedule
    gpa: dict[str, tuple[float, float, float]] = field(default_factory=dict)  # course -> (expected GPA, lo80, hi80)
    gpa_subject: dict[str, float] = field(default_factory=dict)   # subject -> mean forecast (fallback for courses without history)
    gpa_global: float | None = None
    new_courses: set[str] = field(default_factory=set)  # in the current catalog but never seen in any schedule or grade record
    prob: dict[tuple[str, str], float] = field(default_factory=dict)  # (course, quarter code) -> P(offered); used for quarters in pred_quarters
    analog: dict | None = None   # as-of grade-offering grid {O, courses, idx0, cutoff} for the 'analog' risk scheme (set by asof.py)
    _pany: set | None = field(default=None, init=False, repr=False, compare=False)

    def __post_init__(self):
        if not self.prob and self.pred:
            self.prob = {k: v[0] for k, v in self.pred.items()}

    def prob_any(self) -> set:
        """Courses with P(offered) >= PROB_THRESHOLD in at least one probability quarter (cached)."""
        if self._pany is None:
            self._pany = {c for (c, q), p in self.prob.items() if p >= PROB_THRESHOLD}
        return self._pany


def load_data(eng=None) -> Data:
    eng = eng or create_engine(C.DATABASE_URL)
    with eng.connect() as cx:
        crs = pd.read_sql(text("select course_id, title, units_min, units_max, level_band, in_catalog from courses"), cx)
        nodes = pd.read_sql(text("select * from prereq_nodes"), cx)
        edges = pd.read_sql(text("select * from prereq_edges order by parent_id, ord"), cx)
        pred = pd.read_sql(text("select course_id, quarter_code, prob, predicted from offering_predictions"), cx)
        # share of the 3 most recent occurrences of each quarter-of-year in which the course ran
        hist = pd.read_sql(text("""
            with recent as (select quarter_code, q, row_number() over (partition by q order by idx desc) rn
                            from quarters where quarter_code in (select quarter_code from course_offerings))
            select o.course_id, r.q, count(*)::float / 3 as r
            from course_offerings o join recent r using (quarter_code) where r.rn <= 3 group by 1,2"""), cx)
        maj = pd.read_sql(text("select major_id, name, parse_status, requirements from majors"), cx)
    trees = build_trees(nodes, edges)
    gpa, gpa_sub, gpa_glob = {}, {}, None
    with eng.connect() as cx:
        if cx.execute(text("select to_regclass('public.gpa_forecasts')")).scalar():
            fc = pd.read_sql(text("select course_id, expected_gpa, lo80, hi80 from gpa_forecasts"), cx)
            gpa = {r.course_id: (float(r.expected_gpa), float(r.lo80), float(r.hi80)) for r in fc.itertuples()}
            fc["subject"] = fc.course_id.str.rpartition(" ")[0]
            gpa_sub = fc.groupby("subject").expected_gpa.mean().astype(float).to_dict()
            gpa_glob = float(fc.expected_gpa.mean()) if len(fc) else None
    with eng.connect() as cx:
        new_courses = {r[0] for r in cx.execute(text("""select course_id from courses c where in_catalog
                       and not exists (select 1 from course_offerings o where o.course_id = c.course_id)"""))}
    # variable-unit courses are stored with 0 units; treat 0 as unknown so they cost DEFAULT_UNITS and are reported as assumed
    units = {r.course_id: float(r.units_min) for r in crs.itertuples() if pd.notna(r.units_min) and float(r.units_min) > 0}
    prob = {(r.course_id, r.quarter_code): float(r.prob) for r in pred.itertuples()}
    pq = set(pred.quarter_code)
    with eng.connect() as cx:  # calibrated probabilities at the latest cutoff, when the table exists
        if cx.execute(text("select to_regclass('public.offering_probs')")).scalar():
            op = pd.read_sql(text("""select course_id, quarter_code, coalesce(p_model, p_freq) p from offering_probs
                                     where cutoff_code = (select max(cutoff_code) from offering_probs)"""), cx)
            if len(op):
                prob = {(r.course_id, r.quarter_code): float(r.p) for r in op.itertuples() if pd.notna(r.p)}
                pq = set(op.quarter_code)
    with eng.connect() as cx:
        r = cx.execute(text("select max(quarter_code) from course_offerings where in_api")).scalar()
        pub_q = r
        pub = {x[0] for x in cx.execute(text("select course_id from course_offerings where in_api and quarter_code = :q"), {"q": r})} if r else set()
    return Data(
        units=units, trees=trees,
        pred={(r.course_id, r.quarter_code): (float(r.prob), bool(r.predicted)) for r in pred.itertuples()},
        hist={(r.course_id, int(r.q)): float(r.r) for r in hist.itertuples()},
        known=set(crs.course_id),
        majors={r.major_id: dict(name=r.name, status=r.parse_status,
                                 tree=r.requirements if isinstance(r.requirements, dict) else json.loads(r.requirements))
                for r in maj.itertuples()},
        meta={r.course_id: dict(title=r.title if isinstance(r.title, str) else None, level=r.level_band)
              for r in crs.itertuples()},
        published_quarter=pub_q, published=pub, pred_quarters=pq, prob=prob, catalog={r.course_id for r in crs.itertuples() if r.in_catalog},
        gpa=gpa, gpa_subject=gpa_sub, gpa_global=gpa_glob, new_courses=new_courses)


def build_trees(nodes: pd.DataFrame, edges: pd.DataFrame) -> dict[str, Node]:
    kids: dict[int, list[int]] = {}
    for r in edges.itertuples():
        kids.setdefault(r.parent_id, []).append(r.child_id)
    by = {r.node_id: r for r in nodes.itertuples()}

    def build(nid: int) -> Node:
        n = by[nid]
        if n.node_type in ("AND", "OR"):
            return {"op": n.node_type, "args": [build(k) for k in kids.get(nid, [])]}
        if n.node_type == "COURSE":
            return {"course": n.ref_course_id, "min_grade": n.min_grade if isinstance(n.min_grade, str) else None,
                    "concurrent": bool(n.concurrent_ok),
                    "or_equivalent": bool(n.or_equivalent)}
        return {"other": clean_text(n.text)}
    return {r.course_id: build(r.node_id) for r in nodes[nodes.is_root].itertuples()}


def offered(d: Data, course: str, quarter: str, assume_new: bool = False) -> tuple[bool, str, float]:
    if quarter == d.published_quarter:  # the real published schedule beats any prediction
        return (course in d.published), "published UCSB schedule", float(course in d.published)
    if assume_new and course in d.new_courses:  # no schedule history at all: assume it runs (only reachable for mandatory slots and prerequisites)
        return True, "new course, no schedule history (assumed offered)", 0.5
    if quarter in d.pred_quarters:
        p = d.prob.get((course, quarter), 0.0)
        return p >= PROB_THRESHOLD, "model", p
    r = d.hist.get((course, int(quarter[4])), 0.0)
    return r >= 1 / 3 - 1e-9, "same-quarter history (last 3 occurrences)", r


def u(d: Data, c: str, assumed: set) -> float:
    if c in d.units:
        return d.units[c]
    assumed.add(c)
    return DEFAULT_UNITS


def _fixed_courses(t: dict) -> set:
    """Courses the major requires outright (single-option slots anywhere in its requirement tree)."""
    ty = t.get("type")
    if ty == "all_of":
        return set().union(*(_fixed_courses(k) for k in t["items"])) if t["items"] else set()
    if ty == "slots":
        return {slot[0] for slot in t["slots"] if len(slot) == 1}
    return set()


class Planner:
    banned: frozenset = frozenset()   # courses the GPA optimiser may not choose (they could not be scheduled)
    objective = "fewest"   # 'fewest': least extra prerequisite courses (default). 'gpa': highest forecast GPA among options.

    def __init__(self, d: Data):
        self.d = d
        self._refs_cache: dict[str, frozenset] = {}
        self._fixed: set = set()

    def exp_gpa(self, c: str) -> tuple[float | None, str]:
        """(forecast mean GPA, source). Courses without grade history fall back to their subject's mean forecast."""
        d = self.d
        if c in d.gpa:
            return d.gpa[c][0], "forecast"
        sub = c.rpartition(" ")[0]
        if sub in d.gpa_subject:
            return d.gpa_subject[sub], "subject average (no grade history)"
        if d.gpa_global is not None:
            return d.gpa_global, "overall average (no grade history)"
        return None, "none"

    def set_gpa(self, courses) -> float:
        """Unit-weighted mean forecast GPA of a set of courses (courses with no forecast at all count as 0 weight)."""
        num = den = 0.0
        for c in sorted(courses):
            g, _ = self.exp_gpa(c)
            if g is not None:
                w = self.d.units.get(c, DEFAULT_UNITS)
                num, den = num + w * g, den + w
        return num / den if den else 0.0

    def _rank(self, k: int, c: str, s: set) -> tuple:
        """Sort key for alternatives; lower is chosen first."""
        if self.objective == "gpa":
            return (-self.set_gpa(s | {c}), k, c)
        return (k, c)

    def prereq_cost(self, c: str, have: set, stack=frozenset()) -> tuple[float, set]:
        """(#extra courses, set of extra courses) cheapest way to be able to take c."""
        t = self.d.trees.get(c)
        return self._tree_cost(t, have, stack | {c}) if t else (0, set())

    def _tree_cost(self, n, have, stack):
        if n is None:
            return 0, set()
        if "other" in n:
            return 0, set()
        if "course" in n:
            c = n["course"]
            if c in have or c not in self.d.known:
                return (INF, set()) if c not in have and c not in self.d.known else (0, set())
            if c in stack or not (self.offerable(c) or c in self.d.new_courses):  # never-offered alternatives are not usable options
                return INF, set()
            k, s = self.prereq_cost(c, have, stack)
            return (k + 1, s | {c}) if k < INF else (INF, set())
        args = n["args"]
        if n["op"] == "OR":  # same rule as tree.satisfied: real course options outrank free-text conditions
            args = [a for a in args if course_ids(a)] or args
        parts = [self._tree_cost(a, have, stack) for a in args]
        if n["op"] == "AND":
            s = set().union(*(p[1] for p in parts)) if parts else set()
            return (INF if any(p[0] >= INF for p in parts) else len(s)), s
        best = min(parts, key=lambda p: (p[0], sorted(p[1])))
        return best

    def expand(self, t: dict, have: set, notes: list) -> set:
        """Courses to add so that requirement tree `t` is met (supported rules only)."""
        ty = t["type"]
        if ty == "unsupported":
            notes.append(f"{t.get('group','')}: {t.get('name','').strip() or t['kind']} ({t['reason']})")
            return set()
        if ty == "all_of":
            out: set = set()
            for k in t["items"]:
                out |= self.expand(k, have | out, notes)
            return out
        if ty == "slots":
            out = set()
            for slot in t["slots"]:
                if any(c in have or c in out for c in slot):
                    continue
                opts = []
                for c in slot:
                    k, s = self.prereq_cost(c, have | out | self._fixed)
                    opts.append((k + 1 if k < INF else INF, c, s | {c}))
                opts = [o for o in opts if o[1] not in self.banned] or opts
                opts = [o for o in opts if self.offerable(o[1]) or o[1] in self.d.new_courses] or opts
                k, c, s = min(opts, key=lambda o: self._rank(o[0], o[1], o[2]))
                if k < INF:
                    out |= s
                else:
                    notes.append(f"slot {slot}: no schedulable option")
            return out
        if ty == "choose":
            out = set()
            need, unit = t["n"], t["unit"]
            got = sum((self.d.units.get(c, DEFAULT_UNITS) if unit == "credits" else 1) for c in t["pool"] if c in have)
            cand = []
            for c in t["pool"]:
                if c in have or c not in self.d.known or c in self.banned:
                    continue
                k, s = self.prereq_cost(c, have | self._fixed)
                if k < INF:
                    cand.append((k, c, s))
            for k, c, s in sorted(cand, key=lambda o: self._rank(*o)):
                if got >= need:
                    break
                if not self.offerable(c):
                    continue
                out |= s | {c}
                got += self.d.units.get(c, DEFAULT_UNITS) if unit == "credits" else 1
            if got < need:
                notes.append(f"{t.get('name','').strip()}: pool cannot supply {need} {unit}")
            return out
        if ty == "any_of":
            sat = [o for o in t["options"] if self.complete(o, have)]
            if len(sat) >= t["need"]:
                return set()
            scored = []
            for o in t["options"]:
                if o in sat:      # already satisfied options are not planned again
                    continue
                n2: list = []
                add = self.expand(o, have, n2)
                scored.append((len(add) + 10 * len(n2), len(scored), add, n2))
            pick = sorted(scored)[: max(0, t["need"] - len(sat))]
            out = set()
            for _, _, add, n2 in pick:
                out |= add
                notes += n2
            return out
        raise ValueError(ty)

    def offerable(self, c: str) -> bool:
        """Can the course plausibly be scheduled at all (ran in some quarter-of-year recently, or predicted)?"""
        return any(self.d.hist.get((c, q), 0) >= 1 / 3 - 1e-9 for q in (1, 2, 3, 4)) or c in self.d.prob_any()

    def complete(self, t: dict, have: set) -> bool:
        return check_requirement(t, have, self.d.units)[0]

    def generate(self, major_id: str, completed: set, max_units: float = 18, start: str = "20271",
                 horizon: int = 20, summer: bool = False, objective: str = "fewest") -> dict:
        """objective='gpa' chooses, among interchangeable options (alternatives in a slot, courses in a choose-pool), the one
        with the highest forecast GPA. Choices that turn out unschedulable are banned and the plan regenerated; if no valid
        plan results, the default plan is returned and says so."""
        assert objective in ("fewest", "gpa")
        kw = dict(max_units=max_units, start=start, horizon=horizon, summer=summer)
        self.banned, self.objective = frozenset(), "fewest"
        if objective == "fewest" or not self.d.gpa:
            return self._generate(major_id, completed, **kw)
        banned: set = set()
        for _ in range(8):
            self.banned, self.objective = frozenset(banned), "gpa"
            plan = self._generate(major_id, completed, **kw)
            new = set(plan["unplaced"]) - banned
            if not new:
                break
            banned |= new
        self.banned, self.objective = frozenset(), "fewest"
        if not plan["unplaced"] and validate_plan(self.d, plan, completed)["valid"]:
            plan["objective"], plan["banned_choices"] = "gpa", sorted(banned)
            return plan
        plan = self._generate(major_id, completed, **kw)
        plan["objective_note"] = "GPA mode could not produce a valid plan for this major, so the default plan is shown."
        return plan

    def _generate(self, major_id: str, completed: set, max_units: float, start: str, horizon: int, summer: bool) -> dict:
        objective = self.objective
        d, notes = self.d, []
        m = d.majors[major_id]
        self._fixed = _fixed_courses(m["tree"]) - set(completed)
        needed = self.expand(m["tree"], set(completed), notes)
        self._fixed = set()
        # close under prerequisites
        todo = sorted(needed)
        while todo:
            c = todo.pop()
            _, extra = self.prereq_cost(c, completed | needed)
            new = extra - needed
            needed |= new
            todo += sorted(new)
        needed -= set(completed)
        depth = {c: self._chain(c, needed, {}) for c in sorted(needed)}
        have, plan, assumed, unplaced = set(completed), [], set(), set(needed)
        qidx = quarter_index(start)
        for _ in range(horizon):
            q = index_to_code(qidx)
            qidx += 1
            if q[4] == "3" and not summer:
                continue
            taking: list[str] = []
            units = 0.0
            progress = True
            while progress:
                progress = False
                elig = []
                for c in sorted(unplaced - set(taking)):
                    ok, src, pr = offered(d, c, q, assume_new=True)
                    if not ok:
                        continue
                    if satisfied(d.trees.get(c), have, set(taking), other_ok=True) and \
                            units + u(d, c, assumed) <= max_units:
                        elig.append((-depth[c], c, src, pr))
                if elig:
                    elig.sort()
                    _, c, src, pr = elig[0]
                    taking.append(c)
                    units += u(d, c, assumed)
                    progress = True
                    g, gsrc = self.exp_gpa(c)
                    lo_hi = d.gpa.get(c)
                    plan_entry = dict(course_id=c, units=u(d, c, assumed), offering_source=src, offering_prob=round(pr, 3),
                                      title=d.meta.get(c, {}).get("title"),
                                      expected_gpa=round(g, 2) if g is not None else None, gpa_source=gsrc,
                                      gpa_range80=[round(lo_hi[1], 2), round(lo_hi[2], 2)] if lo_hi else None)
                    if not plan or plan[-1]["quarter"] != q:
                        plan.append(dict(quarter=q, courses=[], units=0))
                    plan[-1]["courses"].append(plan_entry)
                    plan[-1]["units"] = units
            have |= set(taking)
            unplaced -= set(taking)
            if not unplaced:
                break
        for qq in plan:
            qq["expected_gpa"] = round(self.set_gpa([c["course_id"] for c in qq["courses"]]), 2) if d.gpa else None
        allc = [c["course_id"] for qq in plan for c in qq["courses"]]
        return dict(major_id=major_id, major=m["name"], major_status=m["status"], start=start, max_units=max_units,
                    new_course_assumptions=sorted(c for c in allc if c in d.new_courses),
                    objective=objective, expected_gpa=round(self.set_gpa(allc), 3) if d.gpa and allc else None,
                    quarters=plan, unplaced=sorted(unplaced), skipped_requirements=sorted(set(notes)),
                    units_assumed_for=sorted(assumed))

    def _chain(self, c: str, needed: set, memo: dict, stack=frozenset()) -> int:
        """Longest chain of needed courses that depend on c (critical-path priority)."""
        if c in memo:
            return memo[c]
        best = 0
        for o in sorted(needed):
            if o not in stack and o != c and c in self._refs(o):
                best = max(best, 1 + self._chain(o, needed, memo, stack | {c}))
        memo[c] = best
        return best

    def _refs(self, c: str) -> frozenset:
        if c in self._refs_cache:
            return self._refs_cache[c]
        t, out = self.d.trees.get(c), set()
        def walk(n):
            if n is None:
                return
            if "op" in n:
                for a in n["args"]:
                    walk(a)
            elif "course" in n:
                out.add(n["course"])
        walk(t)
        self._refs_cache[c] = frozenset(out)
        return self._refs_cache[c]


def check_requirement(t: dict, have: set, units: dict) -> tuple[bool, list[str]]:
    """Interpret a requirement tree against a set of completed courses. Unsupported nodes are
    ignored here (reported separately by the caller)."""
    ty = t["type"]
    if ty == "unsupported":
        return True, []
    if ty == "all_of":
        res = [check_requirement(k, have, units) for k in t["items"]]
        return all(r[0] for r in res), [m for r in res for m in r[1]]
    if ty == "slots":
        miss = [s for s in t["slots"] if not any(c in have for c in s)]
        return not miss, [f"missing one of {s}" for s in miss]
    if ty == "choose":
        got = sum((units.get(c, DEFAULT_UNITS) if t["unit"] == "credits" else 1) for c in t["pool"] if c in have)
        return got >= t["n"], ([] if got >= t["n"] else [f"{t.get('name','').strip()}: have {got} of {t['n']} {t['unit']}"])
    if ty == "any_of":
        ok = [check_requirement(o, have, units)[0] for o in t["options"]]
        return sum(ok) >= t["need"], ([] if sum(ok) >= t["need"] else [f"{t.get('name','').strip()}: {sum(ok)} of {t['need']} options"])
    raise ValueError(ty)


def validate_plan(d: Data, plan: dict, completed: set) -> dict:
    errors: list[str] = []
    have = set(completed)
    seen: set = set()
    for q in plan["quarters"]:
        names = [c["course_id"] for c in q["courses"]]
        if sum(d.units.get(c["course_id"], DEFAULT_UNITS) for c in q["courses"]) > plan["max_units"] + 1e-9:  # recomputed from the catalog, not the plan
            errors.append(f"{q['quarter']}: unit cap exceeded")
        dup = seen & set(names)
        if dup:
            errors.append(f"{q['quarter']}: repeated course {sorted(dup)}")
        seen |= set(names)
        for c in names:
            if not satisfied(d.trees.get(c), have, set(names), other_ok=True):
                errors.append(f"{q['quarter']}: prerequisites of {c} not satisfied")
        have |= set(names)
    ok, missing = check_requirement(plan_tree(d, plan["major_id"]), have, d.units)
    if not ok:
        errors += [f"requirement not covered: {m}" for m in missing]
    if plan["unplaced"]:
        errors.append(f"unscheduled needed courses: {plan['unplaced']}")
    return dict(valid=not errors, errors=errors)


def plan_tree(d: Data, major_id: str) -> dict:
    return d.majors[major_id]["tree"]
