"""Is the planner's finish date the earliest possible? Checks it with an exact solver. Needs Node.js and `pip install ortools`.

    python scripts/check_finish_dates.py      # writes reports/finish_dates.json

For each simulated student the plan's own courses are kept and the solver looks for any way to finish one quarter sooner: same prerequisites,
predicted offerings and unit limit, electives of any size. Lecture clashes are left out, so the solver has it slightly easier. It does not
try other courses for the same requirement, so a sooner finish with different choices is not ruled out."""
from __future__ import annotations

import json
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIMITS = (18, 21)

PLANS_JS = r"""
const fs = require('fs'), site = process.argv[1], limits = JSON.parse(process.argv[2]);
const E = require(site + '/engine.js'), G = require(site + '/degree.js'), read = (f) => JSON.parse(fs.readFileSync(`${site}/data/${f}.json`));
const D = G.load(E.load(read('planner')), read('degrees'), read('schedule')), NOW = Object.keys(D.published).sort()[0] || '20271';
const M = [...D.majors.values()].filter((m) => m.sections.some((s) => s.kind === 'ud')).map((m) => m.id), all = G.quartersFrom(NOW, 28, true), regular = all.filter((q) => q[4] !== '3');
let seed = 7; const rnd = () => { seed = (seed * 1103515245 + 12345) & 0x7fffffff; return seed / 0x7fffffff; }, students = [], out = [];
for (const m of M) for (const k of [0, 3, 6]) students.push([[m], k]);
while (students.length < 3 * M.length + 300) { const a = M[Math.floor(rnd() * M.length)], b = M[Math.floor(rnd() * M.length)]; if (a !== b) students.push([[a, b], Math.floor(rnd() * 8)]); }
for (const cap of limits) for (const [majors, k] of students) {
  const done = G.plan(D, {maxUnits: 16, met: {B: 1}, majors, start: '20244', quick: true}).quarters.slice(0, k).flatMap((q) => q.items);
  const p = G.plan(D, {maxUnits: cap, met: {B: 1}, majors, start: NOW, taken: done.filter((x) => x.id).map((x) => x.id), otherUnits: done.filter((x) => !x.id).reduce((a, x) => a + x.units, 0)});
  const items = p.quarters.flatMap((q) => q.items), n = all.indexOf(regular[regular.indexOf(p.finish) - 1]) + 1, only = (c) => !regular.slice(0, 12).some((q) => G.runs(D, c, q)[0]);
  const least = Math.ceil((p.totals.units - p.totals.taken) / cap - 1e-9), summer = p.finish[4] === '3';
  if (summer || regular.indexOf(p.finish) + 1 <= least) { out.push({least: true}); continue; }                       // no quarter to spare: the units alone need this long
  out.push({cap, quarters: all.slice(0, n).map((q) => q[4] === '3'), taken: [...p.profile.taken], electives: items.filter((x) => x.slot === 'elective').reduce((a, x) => a + x.units, 0), slots: items.filter((x) => x.slot && x.slot !== 'elective').map((x) => x.units),
    courses: items.filter((x) => x.id).map((x) => ({id: x.id, units: x.units, tree: D.d.trees.get(x.id) || null, runs: all.slice(0, n).map((q) => (q[4] === '3' ? only(x.id) : true) && G.runs(D, x.id, q)[0])}))});
}
console.log(JSON.stringify(out));
"""


def names_course(node: dict) -> bool:
    return any(names_course(a) for a in node["args"]) if "op" in node else "course" in node


def sooner(student: dict, seconds: float = 20) -> bool | None:
    """True if the same courses fit in the given quarters, False if that is impossible, None if undecided."""
    from ortools.sat.python import cp_model

    m, courses, taken, quarters = cp_model.CpModel(), student["courses"], set(student["taken"]), range(len(student["quarters"]))
    at = {(i, q): m.new_bool_var("") for i, c in enumerate(courses) for q in quarters if c["runs"][q]}
    same = defaultdict(list)
    for i, c in enumerate(courses):
        same[c["id"]].append(i)
        m.add(sum(at[i, q] for q in quarters if (i, q) in at) == 1)
    for repeats in same.values():
        for q in quarters:
            m.add(sum(at[i, q] for i in repeats if (i, q) in at) <= 1)

    def met(node: dict, q: int):
        """Prerequisites met for a course in quarter q: True, False, or a variable that can only be true if they are."""
        if "op" in node:
            args = node["args"]
            if node["op"] == "OR" and any(names_course(a) for a in args):
                args = [a for a in args if names_course(a)]
            parts = [met(a, q) for a in args]
            every = node["op"] == "AND"
            if any(x is (not every) for x in parts):
                return not every
            parts = [x for x in parts if x is not every]
            if not parts:
                return every
            v = m.new_bool_var("")
            if every:
                for x in parts:
                    m.add_implication(v, x)
            else:
                m.add_bool_or([*parts, v.negated()])
            return v
        if "course" not in node or node["course"] in taken:
            return True
        before = [at[i, r] for i in same.get(node["course"], []) for r in quarters if (i, r) in at and (r < q or (node.get("concurrent") and r == q))]
        if not before:
            return False
        v = m.new_bool_var("")
        m.add_bool_or([*before, v.negated()])
        return v

    for (i, q), x in at.items():
        ok = met(courses[i]["tree"], q) if courses[i]["tree"] else True
        if ok is False:
            m.add(x == 0)
        elif ok is not True:
            m.add_implication(x, ok)
    regular = [q for q in quarters if not student["quarters"][q]]
    slots = {(j, q): m.new_bool_var("") for j in range(len(student["slots"])) for q in regular}
    for j in range(len(student["slots"])):
        m.add(sum(slots[j, q] for q in regular) == 1)
    half = lambda units: round(2 * units)                                    # noqa: E731  units come in halves
    electives = {q: m.new_int_var(0, half(student["cap"]), "") for q in regular}
    m.add(sum(electives.values()) == half(student["electives"]))
    for q in quarters:
        load = [half(courses[i]["units"]) * x for (i, r), x in at.items() if r == q] + [half(student["slots"][j]) * x for (j, r), x in slots.items() if r == q]
        m.add(sum(load) + electives.get(q, 0) <= half(student["cap"]))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = seconds
    status = solver.solve(m)
    return {cp_model.OPTIMAL: True, cp_model.FEASIBLE: True, cp_model.INFEASIBLE: False}.get(status)


def main() -> None:
    r = subprocess.run(["node", "-e", PLANS_JS, str(ROOT / "site"), json.dumps(LIMITS)], capture_output=True, text=True, check=True)
    students = json.loads(r.stdout)
    found = Counter("units alone need this long" if s.get("least") else {True: "could finish sooner", False: "proved", None: "undecided"}[sooner(s)] for s in students)
    out = {"students": len(students), "unit_limits": LIMITS, "earliest_by_units": found["units alone need this long"], "earliest_proved_by_solver": found["proved"],
           "could_finish_a_quarter_sooner": found["could finish sooner"], "undecided": found["undecided"]}
    (ROOT / "reports" / "finish_dates.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
