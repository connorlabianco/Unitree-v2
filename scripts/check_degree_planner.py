"""Measure the full-degree planner (site/degree.js) and re-check every plan it makes. Needs Node.js only.

    python scripts/check_degree_planner.py      # writes reports/degree_planner.json

Groups: every full major from scratch with a four-year target, random double majors, students partway through, students who refuse a
quarter of the suggested courses, and the higher-grades preference. A plan counts as complete when Degree.check finds no error. That
check works from the plan's own list of which course meets which requirement and shares data and prerequisite logic with the planner."""
from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

RUN_JS = r"""
const fs = require('fs'), site = process.argv[1], N = +process.argv[2];
const E = require(site + '/engine.js'), G = require(site + '/degree.js'), read = (f) => JSON.parse(fs.readFileSync(`${site}/data/${f}.json`));
const D = G.load(E.load(read('planner')), read('degrees'));
let seed = 12345;
const rnd = () => { seed = (seed * 1103515245 + 12345) & 0x7fffffff; return seed / 0x7fffffff; }, pick = (x) => x[Math.floor(rnd() * x.length)];
const M = [...D.majors.values()].filter((m) => m.sections.some((s) => s.kind === 'ud')), ids = (p) => p.quarters.flatMap((q) => q.items).filter((x) => x.id);
const base = {start: '20274', maxUnits: 18, met: {B: 1}, taken: []}, pairOf = () => { for (;;) { const a = pick(M), b = pick(M); if (!a.dept.some((x) => b.dept.includes(x))) return [a.id, b.id]; } };
const groups = {
  single: [M.length, (i) => ({...base, majors: [M[i].id], finish: '20312'})],
  double: [N, () => ({...base, majors: pairOf()})],
  partway: [N, () => {
    const majors = rnd() < 0.3 ? pairOf() : [pick(M).id], p = G.plan(D, {...base, majors, start: '20244'}), k = Math.floor(rnd() * 9);
    return {...base, majors, start: '20271', taken: [...new Set(p.quarters.slice(0, k).flatMap((q) => q.items).filter((x) => x.id).map((x) => x.id))], otherUnits: pick([0, 0, 12, 24])};
  }],
  refusals: [N, () => { const majors = [pick(M).id], p = G.plan(D, {...base, majors}); return {...base, majors, rejected: ids(p).filter((x) => !x.required && rnd() < 0.25).map((x) => x.id)}; }],
  grades: [M.length, (i) => ({...base, majors: [M[i].id], objective: 'gpa', maxUnits: pick([14, 16, 20]), summer: rnd() < 0.3})],
};
const out = {majors: M.length, groups: {}}, times = [];
for (const [name, [n, make]] of Object.entries(groups)) {
  const g = {plans: n, complete: 0, failures: []};
  for (let i = 0; i < n; i++) {
    const profile = make(i), t = process.hrtime.bigint(), p = G.plan(D, profile);
    times.push(Number(process.hrtime.bigint() - t) / 1e6);
    const v = G.check(D, p);
    if (v.valid) g.complete++; else if (g.failures.length < 10) g.failures.push({majors: profile.majors, errors: v.errors.slice(0, 3)});
    if (name === 'single') {
      g.within_four_years = (g.within_four_years || 0) + (p.late ? 0 : 1);
      g.advisor = (g.advisor || 0) + (p.quarters.some((q) => q.items.some((x) => x.slot === 'ask' || x.slot === 'sub')) ? 1 : 0);
      g.sources = g.sources || {}; for (const x of ids(p)) g.sources[x.source] = (g.sources[x.source] || 0) + 1;
      (g.units = g.units || []).push(p.totals.units);
    }
    if (name === 'double') { const s = p.shared[0].units; g.max_shared = Math.max(g.max_shared || 0, s); g.over_200 = (g.over_200 || 0) + (p.totals.units > 200 ? 1 : 0); }
  }
  if (g.units) { g.units.sort((a, b) => a - b); g.units = {median: g.units[g.units.length >> 1], max: g.units[g.units.length - 1]}; }
  out.groups[name] = g;
}
times.sort((a, b) => a - b);
out.plan_ms = {median: times[times.length >> 1], p95: times[Math.floor(times.length * 0.95)]};
const all = [...D.majors.values()];
out.catalog = {programs: all.length, full: M.length, pre_majors: all.filter((m) => m.sections.length && !M.includes(m)).length, without_requirements: all.filter((m) => !m.sections.length).length};
console.log(JSON.stringify(out));
"""


def run(n: int) -> dict:
    r = subprocess.run(["node", "-e", RUN_JS, str(ROOT / "site"), str(n)], capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("-n", type=int, default=1000, help="plans in each random group")
    out = run(ap.parse_args().n)
    (ROOT / "reports" / "degree_planner.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
