"""Measure the full-degree planner (site/degree.js) and re-check every plan it makes. Needs Node.js only.

    python scripts/check_degree_planner.py      # writes reports/degree_planner.json

Groups: every full major from scratch with a four-year target, random double majors, students partway through (starting in the published
quarter, half of them leaving out full classes), students already enrolled in classes of that quarter, students who
place classes in quarters of their choice and set units for some quarters, students who refuse a quarter of the suggested courses, transfer
students, and the higher-grades preference. A plan counts as complete when Degree.check finds no error. That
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
const D = G.load(E.load(read('planner')), read('degrees'), read('schedule')), NOW = Object.keys(D.published).sort()[0] || '20271';
let seed = 12345, run = 0;
const SEATS = Object.entries(D.published[NOW]).map(([c, ls]) => [c, run += ls.reduce((a, x) => a + x[2], 0)]);
const rnd = () => { seed = (seed * 1103515245 + 12345) & 0x7fffffff; return seed / 0x7fffffff; }, pick = (x) => x[Math.floor(rnd() * x.length)];
const M = [...D.majors.values()].filter((m) => m.sections.some((s) => s.kind === 'ud')), ids = (p) => p.quarters.flatMap((q) => q.items).filter((x) => x.id);
const base = {start: '20274', maxUnits: 18, met: {B: 1}, taken: []}, pairOf = () => { for (;;) { const a = pick(M), b = pick(M); if (!a.dept.some((x) => b.dept.includes(x))) return [a.id, b.id]; } };
const groups = {
  single: [M.length, (i) => ({...base, majors: [M[i].id], finish: '20312'})],
  double: [N, () => ({...base, majors: pairOf()})],
  partway: [N, () => {
    const majors = rnd() < 0.3 ? pairOf() : [pick(M).id], p = G.plan(D, {...base, majors, start: '20244', quick: true}), k = Math.floor(rnd() * 9);
    return {...base, majors, start: NOW, taken: [...new Set(p.quarters.slice(0, k).flatMap((q) => q.items).filter((x) => x.id).map((x) => x.id))], otherUnits: pick([0, 0, 12, 24]), skipFull: rnd() < 0.5};
  }],
  enrolled: [N, () => {                                                  // partway, and registered for real classes of the published quarter, drawn by how many students are in them
    const majors = rnd() < 0.3 ? pairOf() : [pick(M).id], p = G.plan(D, {...base, majors, start: '20244', quick: true}), k = Math.floor(rnd() * 8), enrolled = new Set();
    for (let want = 3 + Math.floor(rnd() * 3); enrolled.size < want;) { let at = rnd() * SEATS[SEATS.length - 1][1]; enrolled.add(SEATS.find((x) => x[1] >= at)[0]); }
    return {...base, majors, start: NOW, taken: [...new Set(p.quarters.slice(0, k).flatMap((q) => q.items).filter((x) => x.id).map((x) => x.id))], enrolled: [...enrolled]};
  }],
  choices: [N, () => {                                                   // any class in any quarter, units for single quarters, a graduation quarter, every unit limit
    const majors = rnd() < 0.3 ? pairOf() : [pick(M).id], p = G.plan(D, {...base, majors, start: '20244', quick: true}), k = Math.floor(rnd() * 9), quarters = G.quartersFrom(NOW, 10, true), pins = {}, loads = {};
    const later = p.quarters.slice(k).flatMap((q) => q.items).filter((x) => x.id).map((x) => x.id), known = [...D.d.known];
    for (let j = 1 + Math.floor(rnd() * 4); j > 0; j--) pins[rnd() < 0.6 && later.length ? pick(later) : pick(known)] = pick(quarters);
    for (let j = Math.floor(rnd() * 3); j > 0; j--) loads[pick(quarters)] = 4 * Math.floor(rnd() * 8);
    return {...base, majors, start: NOW, taken: [...new Set(p.quarters.slice(0, k).flatMap((q) => q.items).filter((x) => x.id).map((x) => x.id))], pins, loads, maxUnits: pick([15, 18, 21, G.AUTO]), finish: rnd() < 0.5 ? pick(quarters.slice(3).filter((q) => q[4] !== '3')) : ''};
  }],
  refusals: [N, () => { const majors = [pick(M).id], p = G.plan(D, {...base, majors}); return {...base, majors, rejected: ids(p).filter((x) => !x.required && rnd() < 0.25).map((x) => x.id)}; }],
  transfer: [M.length, (i) => {                                          // 105 units, GE done, and most lower-division major courses already taken elsewhere
    const majors = [M[i].id], p = G.plan(D, {...base, majors}), prep = ids(p).filter((x) => x.majors.length && !x.upper && rnd() < 0.8).map((x) => x.id);
    return {...base, majors, start: NOW, taken: prep, credited: prep, otherUnits: 105, met: {all: 1}};
  }],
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
    if (name === 'enrolled') {
      const first = p.quarters[0].items.filter((x) => x.enrolled).map((x) => x.id), asked = [...new Set(profile.enrolled.map((c) => G.countsAs(D, c)))].filter((c) => !p.profile.taken.has(c));
      g.classes = (g.classes || 0) + asked.length; g.kept = (g.kept || 0) + asked.filter((c) => first.includes(c)).length; g.full_kept = (g.full_kept || 0) + asked.filter((c) => G.isFull(D, c, NOW) && first.includes(c)).length;
    }
    if (name === 'choices') for (const [c, q] of Object.entries(p.profile.pins)) { g.placed = (g.placed || 0) + 1; g.stayed = (g.stayed || 0) + (p.quarters.some((z) => z.quarter === q && z.items.some((x) => x.id === c)) ? 1 : 0); }
    if (name === 'transfer') g.two_years = (g.two_years || 0) + (p.quarters.filter((q) => q.quarter[4] !== '3').length <= 6 ? 1 : 0);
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
