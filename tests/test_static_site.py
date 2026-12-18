"""Checks on the web app (site/). Regenerate with: python scripts/export_static.py"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
DATA = SITE / "data"
LIMIT = 25 * 1024 * 1024

pytestmark = pytest.mark.skipif(not (SITE / "index.html").exists(), reason="site/ not generated")


def _files():
    return [f for f in SITE.rglob("*") if f.is_file()]


def _keys(x):
    if isinstance(x, dict):
        for k, v in x.items():
            yield k
            yield from _keys(v)
    elif isinstance(x, list):
        for v in x:
            yield from _keys(v)


def test_index_and_assets_exist():
    for n in ("index.html", "app.js", "engine.js", "degree.js", "worker.js", "style.css"):
        assert (SITE / n).is_file()
    html = (SITE / "index.html").read_text()
    assert "https://" not in re.sub(r"https://github\.com/connorlabianco/(UniTree|unitree-v2)", "", html), "no external resources"
    assert 'src="app.js"' in html and 'href="style.css"' in html   # relative URLs only


def test_no_absolute_or_cdn_urls_in_code():
    for n in ("app.js", "engine.js", "degree.js", "worker.js", "style.css"):
        t = (SITE / n).read_text().replace('href="https://duels.ucsb.edu/petitions/course-load-change"', "")      # a link to follow, not a resource to load
        assert "http://" not in t and "https://" not in t
        assert not re.search(r"""fetch\(\s*['"`]/""", t)


def test_every_json_parses_and_is_clean():
    js = list(DATA.rglob("*.json"))
    assert len(js) > 100
    for f in js:
        obj = json.loads(f.read_text(encoding="utf-8"))
        assert not any("instructor" in str(k).lower() for k in _keys(obj)), f"instructor-like key in {f}"


def test_no_secrets_or_section_level_instructors():
    """Instructor names appear only in instructors.json, which holds public grade averages with small groups removed."""
    for f in _files():
        t = f.read_text(encoding="utf-8", errors="ignore")
        assert "api_key" not in t.lower(), f
        assert not re.search(r'"instructor[_a-z]*"\s*:', t, re.I), f


def test_total_size_under_limit():
    assert sum(f.stat().st_size for f in _files()) < LIMIT


def test_planner_data():
    p = json.loads((DATA / "planner.json").read_text())
    usable = [m for m in p["majors"] if m["status"] != "failed"]
    assert len(usable) > 100 and all(m["tree"] for m in usable)
    assert all(m["reason"] for m in p["majors"] if m["status"] == "failed")
    assert len(p["quarters"]) == 12 and len(p["courses"]) > 10000
    assert all(0 <= x <= 1 for c in p["courses"].values() if len(c) > 3 and c[3] for x in c[3])


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js not installed")
def test_browser_planner_matches_python():
    """tests/planner_cases.json holds plans from the Python planner (scripts/check_browser_planner.py)."""
    cases = json.loads((ROOT / "tests" / "planner_cases.json").read_text())
    script = """
const fs = require('fs'), E = require(process.argv[1] + '/engine.js');
const d = E.load(JSON.parse(fs.readFileSync(process.argv[1] + '/data/planner.json')));
console.log(JSON.stringify(JSON.parse(fs.readFileSync(0)).map((c) => {
  const done = new Set(c.completed), p = new E.Planner(d).generate(c.major, done, {start: c.start, maxUnits: c.max_units, summer: c.summer, objective: c.objective});
  return {quarters: p.quarters.map((q) => [q.quarter, q.courses.map((x) => x.id)]), valid: E.validate(d, p, done).valid};
})));"""
    r = subprocess.run(["node", "-e", script, str(SITE)], input=json.dumps(cases), capture_output=True, text=True, check=True)
    for c, got in zip(cases, json.loads(r.stdout), strict=True):
        assert got == {k: c["expected"][k] for k in ("quarters", "valid")}, (c["major"], c["completed"])


def test_course_shards_cover_index_and_match_js_shard_rule():
    sys.path.insert(0, str(ROOT / "scripts"))
    from export_static import shard_of
    index = json.loads((DATA / "courses" / "index.json").read_text())
    assert len(index) > 10000
    shards: dict = {}
    for cid, title, units in index:
        s = shard_of(cid)
        if s not in shards:
            shards[s] = json.loads((DATA / "courses" / f"{s}.json").read_text())
        assert cid in shards[s], cid
    js = (SITE / "app.js").read_text()
    assert "replace(/[^A-Za-z0-9]+/g, '_').replace(/^_+|_+$/g, '')" in js


def test_results_have_sources_and_no_hardcoded_numbers():
    res = json.loads((DATA / "results.json").read_text())
    assert res["headline"] and res["caveats"]
    assert all(h["source"].startswith("reports/") for h in res["headline"])
    assert all(s["source"].startswith("reports/") for s in res["sections"])
    text = " ".join(c["text"] for c in res["caveats"]).lower()
    assert "silver" in text and "not validated" in text and "test start quarters" in text and "catalog" in text
    for n in ("index.html", "app.js"):
        src = (SITE / n).read_text()
        # numbers in code are limited to layout constants; no measured statistic can be embedded as a decimal literal
        assert not re.search(r"\b0\.\d{3,}\b", src), n
