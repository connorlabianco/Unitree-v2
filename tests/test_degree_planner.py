"""The full-degree planner (site/degree.js), its checker, and the catalog reader behind it."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
node = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js not installed")

SETUP = """
const fs = require('fs'), site = process.argv[1], E = require(site + '/engine.js'), G = require(site + '/degree.js');
const read = (f) => JSON.parse(fs.readFileSync(`${site}/data/${f}.json`)), D = G.load(E.load(read('planner')), read('degrees'));
const base = {start: '20274', maxUnits: 18, met: {B: 1}, taken: []}, plan = (p) => G.plan(D, {...base, ...p}), check = (p) => G.check(D, p);
const items = (p) => p.quarters.flatMap((q) => q.items.map((x) => ({...x, quarter: q.quarter})));
"""


def js(body: str):
    r = subprocess.run(["node", "-e", SETUP + f"console.log(JSON.stringify((() => {{{body}}})()));", str(SITE)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout)


@node
def test_every_full_major_has_a_complete_four_year_plan():
    sys.path.insert(0, str(ROOT / "scripts"))
    from check_degree_planner import run
    r = run(60)
    for name, g in r["groups"].items():
        assert g["complete"] == g["plans"], (name, g["failures"])
    assert r["groups"]["single"]["within_four_years"] == r["majors"] > 100
    assert r["groups"]["double"]["max_shared"] <= 8


@node
def test_checker_catches_broken_plans():
    r = js("""
      const fresh = () => plan({majors: ['BS_STSDS', 'BA_ECON']}), out = {good: check(fresh()).valid}, at = (p, id) => p.quarters.find((q) => q.items.some((x) => x.id === id));
      const damage = {
        order: (p) => { const a = at(p, 'PSTAT 120A'), b = at(p, 'PSTAT 120B'), i = a.items.findIndex((x) => x.id === 'PSTAT 120A'), j = b.items.findIndex((x) => x.id === 'PSTAT 120B'); [a.items[i], b.items[j]] = [b.items[j], a.items[i]]; },
        missing: (p) => { const q = at(p, 'PSTAT 131'); q.items = q.items.filter((x) => x.id !== 'PSTAT 131'); },
        overload: (p) => { p.quarters[0].items.push(...p.quarters.pop().items); },
        reused: (p) => { const c = p.cert[0], k = Object.keys(c).filter((x) => Array.isArray(c[x]) && c[x].some((v) => /^PSTAT 1[3-9]/.test(v)))[0]; c[k][c[k].length - 1] = c[k][0]; },
        shared: (p) => { p.profile.majors = ['BS_STSDS', 'BS_STSDS']; p.cert = [p.cert[0], p.cert[0]]; },
        ge: (p) => { for (const q of p.quarters) q.items = q.items.filter((x) => !(x.ge && x.ge.length && !x.majors.length)); },
      };
      for (const [k, f] of Object.entries(damage)) { const p = fresh(); f(p); out[k] = check(p).errors.length; }
      return out;""")
    assert r.pop("good") is True
    assert min(r.values()) > 0, json.dumps(r)


@node
def test_student_choices_are_respected():
    r = js("""
      const first = plan({majors: ['BS_STSDS']}), ge = items(first).find((x) => x.why && x.why.some((w) => w.ge));
      const no = plan({majors: ['BS_STSDS'], rejected: [ge.id, 'PSTAT 120A']}), kept = items(no).find((x) => x.id === 'PSTAT 120A');
      const taken = plan({majors: ['BS_STSDS'], taken: ['MATH 3A', ge.id]}), want = plan({majors: ['BS_STSDS'], wanted: ['PHIL 4']});
      const early = plan({majors: ['BS_STSDS'], finish: '20291'}), target = plan({majors: ['BS_STSDS'], finish: '20314'});
      const alts = G.alternatives(D, first, ge.key).map((a) => a.id), swap = plan({majors: ['BS_STSDS'], rejected: [ge.id], wanted: [alts[0]]});
      return {refused: items(no).some((x) => x.id === ge.id), kept: !!kept && kept.rejected, noValid: check(no).valid, again: items(taken).some((x) => x.id === 'MATH 3A' || x.id === ge.id),
        want: items(want).some((x) => x.id === 'PHIL 4'), early: early.late, earlyValid: check(early).valid, target: !target.late && target.finish <= '20314', swap: items(swap).some((x) => x.id === alts[0]) && check(swap).valid};""")
    assert r == dict(refused=False, kept=True, noValid=True, again=False, want=True, early=True, earlyValid=True, target=True, swap=True)


@node
def test_rules_for_units_general_education_and_credit_order():
    r = js("""
      const ls = G.geRules(D, ['BA_ECON']), bs = G.geRules(D, ['BS_STSDS']), both = G.geRules(D, ['BS_STSDS', 'BA_ECON']), engr = G.geRules(D, ['BS_EE']);
      const cs = plan({majors: ['BS_CMPSC'], taken: []}), w = plan({majors: ['BS_CMPSC'], wanted: ['CMPSC 8']}), q = (p, id) => (items(p).find((x) => x.id === id) || {}).quarter;
      return {ba: [ls.D, ls.E, ls.F, ls.G, ls.WRT, ls.EUR], bs: [bs.D, bs.F, bs.EUR || 0], both: [both.D, both.EUR], engr: [engr.D, engr.WRT, engr.C || 0], ee: plan({majors: ['BS_EE']}).totals.goal,
        language: plan({majors: ['BA_ECON'], met: {}}).totals.goal, order: q(w, 'CMPSC 8') < q(w, 'CMPSC 16'), upper: cs.totals.upper >= 60 && cs.totals.units >= 180};""")
    assert r == dict(ba=[3, 3, 2, 2, 6, 1], bs=[2, 1, 0], both=[3, 1], engr=[2, 4, 0], ee=189, language=184, order=True, upper=True)


def reader(rules, sets=None, known=("A 100", "A 101", "A 102", "A 1", "A 1L", "B 1")):
    from unitree.etl.degrees import Reader
    r = Reader(sets or {}, set(known), {})
    r.index(rules)
    return r


def rule(rid, cond, values=(), **kw):
    return dict(id=rid, condition=cond, value=dict(condition="courses", values=[dict(value=v, logic=lg) for v, lg in values]), **kw)


def test_reader_keeps_lecture_and_lab_together():
    r = rule("r", "completedAtLeastXOf", [(["A 1", "A 1L"], "and"), (["B 1"], "and")], restriction=1)
    n = reader([r]).node(r)
    assert n["t"] == "any" and n["options"][0] == dict(t="req", slots=[["A 1"], ["A 1L"]])


def test_reader_expands_named_lists_and_reads_prose():
    s = {"S1": dict(dynamicCourseList=["A 100", "A  101", "GONE 5"])}
    r = dict(id="r", condition="minimumCredits", credits=8, value=dict(condition="courseSets", values=[dict(value=["S1"], logic="or")]))
    assert reader([r], s).node(r) == dict(t="u", n=8.0, pool=["A 100", "A 101"], name="")
    prose = lambda t: reader([]).node(dict(id="x", condition="freeformText", value=t))  # noqa: E731
    assert prose("52 UD units are required, distributed as follows:") is None
    assert prose("Successful completion of the freshman audition")["t"] == "do"
    assert prose("Completion of the sixth quarter (or equivalent) of a foreign language")["level"] == 6
    assert prose("One course approved by the department")["t"] == "ask"


def test_degree_data_is_consistent():
    d = json.loads((SITE / "data" / "degrees.json").read_text())
    assert len(d["majors"]) > 140 and sum(bool(m["sections"]) for m in d["majors"]) > 130
    assert all(isinstance(v, list) and v for v in d["lists"].values())
    used = []

    def walk(n):
        if isinstance(n.get("pool"), str):
            used.append(n["pool"])
        for k in n.get("items", []) + n.get("options", []):
            walk(k)
    for m in d["majors"]:
        for s in m["sections"]:
            for n in s["items"]:
                walk(n)
    assert set(used) <= set(d["lists"])
    assert {a for c in d["courses"].values() for a in c.get("g", [])} == {"A1", "A2", "B", "C", "D", "E", "F", "G"}


def test_instructor_data_hides_small_groups():
    rows = [r for v in json.loads((SITE / "data" / "instructors.json").read_text()).values() for r in v]
    assert len(rows) > 1000 and all(n >= 50 and k >= 2 and half > 0 and abs(gap) < 2 for _, gap, half, n, k, _ in rows)
