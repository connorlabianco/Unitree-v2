"""Check that the browser planner (site/engine.js) gives the same plans as the Python planner. Needs the database and Node.js.

    python scripts/check_browser_planner.py      # writes reports/browser_planner.json and tests/planner_cases.json

Every parsed major is planned with no completed courses and with random sets of completed courses, start quarters, unit caps and
objectives. Plans must match course by course. Schedule risk uses different random numbers, so on-time shares are compared
within simulation error.
"""
from __future__ import annotations

import json
import random
import subprocess
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from unitree.api.main import recalibrated_probs  # noqa: E402
from unitree.planner.plan import Planner, load_data, offered, validate_plan  # noqa: E402
from unitree.planner.risk import simulate  # noqa: E402
from unitree.prereq.tree import satisfied  # noqa: E402

RUN_JS = """
const fs = require('fs'), E = require(process.argv[1] + '/engine.js');
const d = E.load(JSON.parse(fs.readFileSync(process.argv[1] + '/data/planner.json')));
const out = JSON.parse(fs.readFileSync(0)).map((c) => {
  const done = new Set(c.completed), o = {start: c.start, maxUnits: c.max_units, summer: c.summer};
  if (c.kind === 'risk') { const r = E.simulate(d, c.major, done, {...o, samples: c.samples}); return r.feasible ? [r.onTime, r.expectedDelay] : null; }
  if (c.kind === 'eligible') return E.eligible(d, done, c.start).map((x) => x.id);
  const p = new E.Planner(d).generate(c.major, done, {...o, objective: c.objective});
  return {quarters: p.quarters.map((q) => [q.quarter, q.courses.map((x) => x.id)]), valid: E.validate(d, p, done).valid, gpa: p.gpa};
});
console.log(JSON.stringify(out));
"""


def run_js(cases: list[dict]) -> list:
    r = subprocess.run(["node", "-e", RUN_JS, str(ROOT / "site")], input=json.dumps(cases), capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


def python_plan(d, p, c) -> dict:
    done = set(c["completed"])
    plan = p.generate(c["major"], done, max_units=c["max_units"], start=c["start"], summer=c["summer"], objective=c["objective"])
    return dict(quarters=[[q["quarter"], [x["course_id"] for x in q["courses"]]] for q in plan["quarters"]], valid=validate_plan(d, plan, done)["valid"], gpa=plan["expected_gpa"])


def main(per_major: int = 12) -> None:
    d = load_data()
    p, rng = Planner(d), random.Random(0)
    majors = sorted(k for k, m in d.majors.items() if m["status"] != "failed")
    cases = []
    for m in majors:
        fresh = dict(kind="plan", major=m, completed=[], start="20271", max_units=18, summer=False)
        cases += [dict(fresh, objective="fewest"), dict(fresh, objective="gpa")]
        own = sorted({x for _, q in python_plan(d, p, cases[-2])["quarters"] for x in q})
        for _ in range(per_major):
            done = rng.sample(own, rng.randint(0, len(own))) + rng.sample(sorted(d.catalog), rng.randint(0, 6))
            cases.append(dict(kind="plan", major=m, completed=sorted(set(done)), start=rng.choice(["20271", "20272", "20274", "20281"]),
                              max_units=rng.choice([12, 16, 18, 21]), summer=rng.random() < 0.2, objective=rng.choice(["fewest", "gpa"])))
    py, js = [python_plan(d, p, c) for c in cases], run_js(cases)
    bad = [i for i, (a, b) in enumerate(zip(py, js)) if a["quarters"] != b["quarters"] or a["valid"] != b["valid"] or abs((a["gpa"] or 0) - (b["gpa"] or 0)) > 6e-4]
    for i in bad[:5]:
        print("DIFFERENT", {k: v for k, v in cases[i].items()}, "\n  python", py[i], "\n  browser", js[i])

    el = [dict(kind="eligible", completed=c["completed"], start=c["start"], max_units=18, summer=False) for c in cases if c["completed"]][:200]
    el_py = [sorted(x for x in d.catalog if x not in c["completed"] and offered(d, x, c["start"])[0] and satisfied(d.trees.get(x), set(c["completed"]), set())) for c in el]
    el_bad = sum(a != b for a, b in zip(el_py, run_js(el)))

    valid = [c for c, r in zip(cases, py) if r["valid"] and r["quarters"] and c["objective"] == "fewest"]
    rk = [dict(c, kind="risk", samples=300) for c in rng.sample(valid, 60)]
    probs = recalibrated_probs(d.prob)
    rk_py = [simulate(p, c["major"], set(c["completed"]), c["start"], probs, S=300, max_units=c["max_units"], summer=c["summer"], attribute=False) for c in rk]
    rk_js = run_js(rk)
    z = [(b[0] - a["p_on_time"]) / max(np.sqrt(2 * 0.25 / 300) if a["p_on_time"] in (0, 1) else np.sqrt(2 * a["p_on_time"] * (1 - a["p_on_time"]) / 300), 1e-9) for a, b in zip(rk_py, rk_js)]
    diff = [b[0] - a["p_on_time"] for a, b in zip(rk_py, rk_js)]

    fresh = [r for c, r in zip(cases, py) if not c["completed"] and c["objective"] == "fewest" and c["start"] == "20271" and c["max_units"] == 18 and not c["summer"]]
    rep = dict(plans_compared=len(cases), plans_identical=len(cases) - len(bad), majors=len(majors), eligible_lists_compared=len(el), eligible_lists_identical=len(el) - el_bad,
               risk_cases=len(rk), risk_samples=300, risk_mean_difference=float(np.mean(diff)), risk_max_abs_difference=float(np.max(np.abs(diff))), risk_max_abs_z=float(np.max(np.abs(z))),
               fresh_start_valid=sum(r["valid"] and bool(r["quarters"]) for r in fresh[:len(majors)]))
    (ROOT / "reports/browser_planner.json").write_text(json.dumps(rep, indent=1))
    keep = rng.sample(range(len(cases)), 80)
    (ROOT / "tests/planner_cases.json").write_text(json.dumps([dict(cases[i], expected=py[i]) for i in sorted(keep)], separators=(",", ":")))
    print(json.dumps(rep, indent=1))
    if bad or el_bad:
        sys.exit(1)


if __name__ == "__main__":
    main()
