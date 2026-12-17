"""Checks on the generated static demo site (site/). Regenerate with: python scripts/export_static.py"""
from __future__ import annotations

import json
import os
import re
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
    for n in ("index.html", "app.js", "style.css"):
        assert (SITE / n).is_file()
    html = (SITE / "index.html").read_text()
    assert "https://" not in re.sub(r"https://github\.com/connorlabianco/(UniTree|unitree-v2)", "", html), "no external resources"
    assert 'src="app.js"' in html and 'href="style.css"' in html   # relative URLs only


def test_no_absolute_or_cdn_urls_in_code():
    for n in ("app.js", "style.css"):
        t = (SITE / n).read_text()
        assert "http://" not in t and "https://" not in t
        assert not re.search(r"""fetch\(\s*['"`]/""", t)


def test_every_json_parses_and_is_clean():
    js = list(DATA.rglob("*.json"))
    assert len(js) > 100
    for f in js:
        obj = json.loads(f.read_text(encoding="utf-8"))
        assert not any("instructor" in str(k).lower() for k in _keys(obj)), f"instructor-like key in {f}"


def test_no_secrets_or_instructor_fields_anywhere():
    for f in _files():
        t = f.read_text(encoding="utf-8", errors="ignore")
        assert "api_key" not in t.lower(), f
        assert not re.search(r'"instructor[_a-z]*"\s*:', t, re.I), f
        if f.suffix in (".js", ".html", ".css"):
            assert "instructor" not in t.lower(), f


def test_total_size_under_limit():
    assert sum(f.stat().st_size for f in _files()) < LIMIT


def test_majors_and_plans_consistent():
    majors = json.loads((DATA / "majors.json").read_text())
    ok = [m for m in majors if m["plan_available"]]
    assert ok and len(majors) > len(ok)
    for m in majors:
        if m["plan_available"]:
            e = json.loads((DATA / "plans" / f"{m['major_id']}.json").read_text())
            assert e["objectives"]["fewest"]["validation"]["valid"]
            assert "gpa" not in e["objectives"] or e["objectives"]["gpa"]["validation"]["valid"]
            r = e["risk"]
            assert r["status"] and r["disclaimer"] and "graduat" in r["disclaimer"]
            assert r["validated"] is False or r["status"] == "validated"
            assert isinstance(r["in_validated_range"], bool)
        else:
            assert m["reason"]


def test_risk_percentage_rule_matches_api():
    """The page must only show a percentage when in_validated_range; the JSON must carry the flag consistently."""
    from_json = []
    for f in (DATA / "plans").glob("*.json"):
        r = json.loads(f.read_text())["risk"]
        k = r["risk"]
        if not k.get("infeasible_plan"):
            window_end = "20293"
            assert r["in_validated_range"] == (k["planned_last_quarter"] <= window_end)
            from_json.append(r["in_validated_range"])
    assert from_json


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


def test_plans_revalidate_with_planner():
    """Re-run the independent validator on the exported plans (needs the database)."""
    sqlalchemy = pytest.importorskip("sqlalchemy")
    if os.environ.get("CI"):
        pytest.skip("CI rebuilds the database from the live catalog, which may differ from the snapshot the committed site was exported from")
    sys.path.insert(0, str(ROOT))
    from unitree import config as C
    from unitree.planner.plan import load_data, validate_plan
    try:
        eng = sqlalchemy.create_engine(C.DATABASE_URL)
        with eng.connect():
            pass
        d = load_data(eng)
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"database not available: {type(e).__name__}")
    n = 0
    for f in (DATA / "plans").glob("*.json"):
        e = json.loads(f.read_text())
        for ob in e["objectives"].values():
            assert validate_plan(d, ob["plan"], set())["valid"], f.name
            n += 1
    assert n >= 80
