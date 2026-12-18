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
const read = (f) => JSON.parse(fs.readFileSync(`${site}/data/${f}.json`)), D = G.load(E.load(read('planner')), read('degrees'), read('schedule'));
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
    r = run(40)
    for name, g in r["groups"].items():
        assert g["complete"] == g["plans"], (name, g["failures"])
    assert r["groups"]["single"]["within_four_years"] == r["majors"] > 100
    assert r["groups"]["double"]["max_shared"] <= 8
    assert r["groups"]["choices"]["placed"] == r["groups"]["choices"]["stayed"] > 40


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


@node
def test_transfer_credit_counts_once_and_ge_follows_igetc():
    r = js("""
      const t = (x) => plan({majors: ['BS_STSDS'], start: '20271', taken: ['MATH 3A', 'MATH 3B'], credited: ['MATH 3A', 'MATH 3B'], otherUnits: 105, met: {all: 1}, ...x}), a = t({}), twice = t({credited: []});
      const ge = Object.entries(a.ge.need).filter(([, n]) => n).map(([k]) => k), amh = t({met: {all: 1, AMH: 1}});
      return {valid: check(a).valid, taken: a.totals.taken, twice: twice.totals.taken, again: items(a).some((x) => x.id === 'MATH 3A'), ge, amh: Object.values(amh.ge.need).every((n) => !n), goal: a.totals.goal, upper: a.totals.upper >= 60};""")
    assert r == dict(valid=True, taken=105, twice=113, again=False, ge=["AMH"], amh=True, goal=180, upper=True)


@node
def test_transfer_students_can_skip_lower_division_major_courses():
    r = js("""
      const bad = [];
      for (const m of [...D.majors.values()].filter((m) => m.sections.some((s) => s.kind === 'ud'))) {
        const p = plan({majors: [m.id], start: '20271', otherUnits: 105, met: {all: 1}, prepDone: true}), low = items(p).filter((x) => x.id && G.numberOf(x.id) < 100 && !x.why.every((w) => w.ge));
        if (low.length || !check(p).valid) bad.push([m.id, low.map((x) => x.id), check(p).errors[0]]);
      }
      return bad;""")
    assert r == [], r


@node
def test_published_quarter_uses_real_lectures():
    r = js("""
      const q = Object.keys(D.published).sort()[0], rows = D.published[q], out = {clash: 0, full: 0, absent: 0, plans: 0};
      const over = (a, b) => a[0].some(([d1, s1, e1]) => b[0].some(([d2, s2, e2]) => s1 < e2 && s2 < e1 && [...d1].some((x) => d2.includes(x))));
      for (const m of [...D.majors.values()].filter((m) => m.sections.some((s) => s.kind === 'ud'))) {
        const now = plan({majors: [m.id], start: q, skipFull: true}).quarters.find((x) => x.quarter === q), got = now ? now.items.filter((x) => x.id) : [];
        out.plans++;
        for (const x of got) { if (!rows[x.id]) out.absent++; else if (rows[x.id].every((l) => l[4] || (l[3] && l[2] >= l[3]))) out.full++; }
        for (let i = 0; i < got.length; i++) for (let j = i + 1; j < got.length; j++) if (over(got[i].lecture, got[j].lecture)) out.clash++;
      }
      const first = (p) => p.quarters[0].items.filter((i) => i.id), held = [...D.majors.keys()].map((m) => [m, first(plan({majors: [m], start: q})).find((i) => i.full)]).filter((h) => h[1]);
      out.kept = held.length; out.moved = held.filter(([m, i]) => { const p = plan({majors: [m], start: q, noSeat: [`${i.id}|${q}`]}); return check(p).valid && !first(p).some((x) => x.id === i.id); }).length;
      const full = Object.keys(rows).find((c) => G.isFull(D, c, q) && /^PSTAT 1/.test(c));
      out.seat = full ? items(plan({majors: ['BS_STSDS'], start: q, wanted: [full], taken: ['MATH 3A', 'MATH 3B', 'MATH 4A', 'MATH 6A', 'PSTAT 120A', 'PSTAT 120B', 'PSTAT 10', 'CMPSC 8']})).some((x) => x.id === full) : true;
      return out;""")
    assert r["plans"] > 100 and r["clash"] == r["full"] == r["absent"] == 0 and r["seat"] and r["moved"] == r["kept"] > 20, r


@node
def test_any_scheduled_class_can_be_entered_as_enrolled():
    """A student may be in a class that is full, restricted, graduate level, online or new to the catalog. None may be dropped."""
    r = js("""
      const q = Object.keys(D.published).sort()[0], all = Object.keys(D.published[q]), out = {classes: all.length};
      out.unread = all.filter((c) => !G.findCourses(D, `Winter 2027 ${c.replace(/ (\\S+)$/, '   $1')} - TITLE`).found.some((f) => f[0] === c));
      out.hidden = all.length - G.next(D, {majors: ['BA_ECON'], taken: []}, q, 'all').length;
      out.lost = []; out.invalid = [];
      for (const c of all.filter((_, i) => i % 15 === 0)) {
        const p = plan({majors: ['BA_ECON'], start: q, enrolled: [c]}), as = G.countsAs(D, c);
        if (!p.quarters[0].items.some((x) => x.enrolled && x.id === as)) out.lost.push(c);
        if (!check(p).valid) out.invalid.push(c);
      }
      return out;""")
    assert r["classes"] > 2000 and r["hidden"] == 0 and not r["unread"] and not r["lost"] and not r["invalid"], r


@node
def test_enrolled_classes_shape_the_plan():
    r = js("""
      const q = Object.keys(D.published).sort()[0], taken = ['MATH 3A', 'MATH 3B', 'MATH 4A', 'PSTAT 120A'], x = {majors: ['BS_STSDS'], start: q, taken}, now = ['PSTAT 120B', 'MATH 6A', 'PSTAT 10'];
      const p = plan({...x, enrolled: now}), few = plan({...x, enrolled: ['PSTAT 120B']}), online = G.countsAs(D, 'LING W 12'), lab = plan({...x, enrolled: ['PSTAT 199'], units: {'PSTAT 199': 2}});
      const again = items(p).filter((i) => !i.enrolled).some((i) => now.includes(i.id)), first = p.quarters[0].items;
      return {settled: first.length === 3 && first.every((i) => i.enrolled), again, valid: check(p).valid, enrolled: p.totals.enrolled, sum: p.totals.taken + p.totals.enrolled + p.totals.planned === p.totals.units,
        major: first.every((i) => i.majors.length), more: few.quarters[0].items.length > 1 && check(few).valid, online, units: lab.totals.enrolled, next: G.next(D, {...base, ...x, enrolled: now}, q, 'all').some((c) => now.includes(c.id))};""")
    assert r == dict(settled=True, again=False, valid=True, enrolled=13, sum=True, major=True, more=True, online="LING 12", units=2, next=False)


@node
def test_student_can_put_any_class_in_any_quarter():
    r = js("""
      const q = Object.keys(D.published).sort()[0], x = {majors: ['BS_STSDS'], start: q, taken: ['MATH 3A', 'MATH 3B', 'MATH 4A', 'PSTAT 10', 'PSTAT 120A']}, where = (p, c) => p.quarters.filter((z) => z.items.some((i) => i.id === c)).map((z) => z.quarter);
      const free = plan(x), now = plan({...x, pins: {'PSTAT 174': q}}), far = plan({...x, pins: {'PSTAT 174': '20282', 'ART 1A': '20274'}}), bad = plan({...x, pins: {'PSTAT 174': q}});
      bad.quarters.forEach((z) => { z.items = z.items.filter((i) => i.id !== 'PSTAT 174'); });
      return {before: where(free, 'PSTAT 174')[0] > q, now: where(now, 'PSTAT 174'), needs: now.quarters[0].items.find((i) => i.id === 'PSTAT 174').checks, valid: check(now).valid && check(far).valid, far: [where(far, 'PSTAT 174'), where(far, 'ART 1A')],
        ready: far.quarters.flatMap((z) => z.items).find((i) => i.id === 'PSTAT 174').checks, noticed: !check(bad).valid};""")
    assert r == dict(before=True, now=["20271"], needs=["needs PSTAT 120B first"], valid=True, far=[["20282"], ["20274"]], ready=[], noticed=True)


@node
def test_units_can_be_set_for_one_quarter():
    r = js("""
      const q = Object.keys(D.published).sort()[0], x = {majors: ['BA_ECON'], start: q}, units = (p, z) => (p.quarters.find((y) => y.quarter === z) || {units: 0}).units, full = plan({...x, loads: {'20272': 24}}), none = plan({...x, loads: {'20272': 0}});
      const in12 = ['PSTAT 120B', 'ECON 100B', 'CMPSC 16'], settled = plan({...x, enrolled: in12}), more = plan({...x, enrolled: in12, loads: {[q]: 20}});
      return {full: units(full, '20272') > 20, none: units(none, '20272'), settled: units(settled, q), more: units(more, q) > 12 && units(more, q) <= 20, valid: [full, none, settled, more].every((p) => check(p).valid)};""")
    assert r == dict(full=True, none=0, settled=12, more=True, valid=True)


@node
def test_graduation_quarter_is_met_whenever_units_allow():
    r = js("""
      const x = {majors: ['BS_STSDS', 'BA_ECON'], start: '20271', taken: ['WRIT 2', 'MATH 3A', 'ECON 1', 'MATH 3B', 'ECON 2', 'PSTAT 10', 'MATH 4A', 'CMPSC 8', 'HIST 17B', 'MATH 6A', 'PSTAT 120A', 'ECON 10A']};
      const tight = {...x, finish: '20282'}, kept = plan(tight), open = plan({...tight, maxUnits: G.AUTO}), ways = G.ways(D, {...base, ...tight}), soon = plan({...x, finish: '20271', maxUnits: G.AUTO});
      return {late: kept.late, why: kept.why.kind, capped: kept.quarters.every((q) => q.units <= 18), open: !open.late && open.finish <= '20282' && check(open).valid, ways: ways.length > 0 && ways.every((w) => { const p = plan({...tight, ...w.patch}); return !p.late && check(p).valid; }),
        never: soon.late && soon.why.kind === 'order' && soon.why.sequence.length > 1 && check(soon).valid};""")
    assert r == dict(late=True, why="units", capped=True, open=True, ways=True, never=True)


@node
def test_plans_use_the_units_they_are_allowed():
    """Guards against plans that run a quarter or more past what their units need."""
    r = js("""
      const regular = G.quartersFrom('20271', 30, false); let over = 0, n = 0;
      for (const m of [...D.majors.values()].filter((m) => m.sections.some((s) => s.kind === 'ud') && m.degree === 'BA')) {
        const p = plan({majors: [m.id], start: '20271', maxUnits: 18}); n++;
        if (regular.indexOf(p.finish) + 1 > Math.ceil((p.totals.units - p.totals.taken) / 18)) over++;
      }
      return {n, over};""")
    assert r["n"] > 50 and r["over"] <= 0.15 * r["n"], r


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


def test_schedule_data():
    s = json.loads((SITE / "data" / "schedule.json").read_text())
    assert set(s["classes"]) == {c for v in s["published"].values() for c in v}
    assert s["published"] and all(len(v) > 2000 for v in s["published"].values())
    assert all(len(x) == 5 for v in s["published"].values() for ls in v.values() for x in ls)
    assert all(0 <= full <= n and 0 <= typical <= 1.2 for full, n, typical in s["fill"].values())


def test_instructor_data_hides_small_groups():
    rows = [r for v in json.loads((SITE / "data" / "instructors.json").read_text()).values() for r in v]
    assert len(rows) > 1000 and all(n >= 50 and k >= 2 and half > 0 and abs(gap) < 2 for _, gap, half, n, k, _ in rows)
