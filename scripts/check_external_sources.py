"""Cross-check our staged prerequisite data against two public pages, on a fixed random sample of courses.

  1. catalog.ucsb.edu (official, live General Catalog): is OUR prerequisite text identical to what it shows?
  2. ucsbplat.com (student-run GOLD front end): do its prerequisite TREES agree with OUR parsed trees?

Neither is ground truth for parser accuracy (that is the hand-labelled gold set); both are sanity checks.
Polite by design: fixed sample, 1 request/second, identifying User-Agent, robots.txt allows both, responses cached on disk
so a rerun makes no requests.   python scripts/check_external_sources.py [--n 100]
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import random
import re
import sys
import time
import urllib.parse
from pathlib import Path

import requests
from sqlalchemy import create_engine, text

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from unitree import config as C  # noqa: E402
from unitree.planner.plan import load_data  # noqa: E402

UA = "unitree-v2-datacheck/1.0 (student portfolio project; low-rate sample)"
CACHE = C.RAW / "external_checks"
PAUSE = 1.0


def get(url: str) -> str | None:
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / (hashlib.sha1(url.encode()).hexdigest() + ".html")
    if f.exists():
        return f.read_text()
    time.sleep(PAUSE)
    r = requests.get(url, headers={"User-Agent": UA}, timeout=40)
    if r.status_code != 200:
        return None
    f.write_text(r.text)
    return r.text


def norm_text(s: str) -> str:
    s = html.unescape(re.sub(r"<[^>]+>", " ", s or "")).replace("\xa0", " ")
    s = re.sub(r"^\s*pre-?requisites?\s*:\s*", "", s, flags=re.I)
    return re.sub(r"\s+", " ", s).strip().rstrip(".").strip().lower()


def catalog_prereq(page: str) -> str | None:
    m = re.search(r'<h3 class="field-label">Prerequisites</h3>.*?<article[^>]*>(.*?)</article>', page, re.S)
    return norm_text(m.group(1)) if m else ""


def simplify(n):
    """-> course string | ('AND'|'OR', sorted tuple of children) | None, with single-child and same-operator nesting collapsed."""
    if n is None or "other" in n:
        return None
    if "course" in n:
        return n["course"]
    kids = [simplify(a) for a in n["args"]]
    kids = [k for k in kids if k is not None]
    flat = []
    for k in kids:
        flat += list(k[1]) if isinstance(k, tuple) and k[0] == n["op"] else [k]
    if not flat:
        return None
    return flat[0] if len(flat) == 1 else (n["op"], tuple(sorted(flat, key=repr)))


def plat_tree(page: str, course_id: str):
    m = re.search(r'data-pg-data>(.*?)</script>', page, re.S)
    if not m:
        return "nodata"
    g = json.loads(m.group(1))["graph"]

    def conv(n):
        if n["type"] == "course":
            return {"course": n["acronym"]}
        return {"op": n["type"].upper(), "args": [conv(c) for c in n["children"]]}
    own = (g.get("prerequisites") or {}).get(g.get("name"))
    return conv(own) if own else None


def leaves(s):
    return {s} if isinstance(s, str) else (set().union(*(leaves(k) for k in s[1])) if s else set())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=100)
    n = ap.parse_args().n
    d = load_data()
    with create_engine(C.DATABASE_URL).connect() as cx:
        rows = cx.execute(text("select course_id, text from prereq_raw where course_id in (select course_id from courses where in_catalog) order by 1")).all()
    random.Random(11).shuffle(rows)
    sample = rows[:n]
    cat = dict(n=0, identical=0, different=0, unavailable=0, examples=[])
    plat = dict(n=0, same_course_set=0, same_structure=0, unavailable=0, examples=[])
    for cid, ours in sample:
        enc = urllib.parse.quote(cid)
        pg = get(f"https://catalog.ucsb.edu/courses/{enc}")
        if pg is None:
            cat["unavailable"] += 1
        else:
            cat["n"] += 1
            theirs = catalog_prereq(pg)
            if theirs == norm_text(ours):
                cat["identical"] += 1
            else:
                cat["different"] += 1
                if len(cat["examples"]) < 8:
                    cat["examples"].append(dict(course=cid, ours=norm_text(ours)[:160], live_catalog=theirs[:160]))
        pp = get(f"https://ucsbplat.com/curriculum/course/{enc}")
        t = plat_tree(pp, cid) if pp else None
        if pp is None or t == "nodata":
            plat["unavailable"] += 1
            continue
        plat["n"] += 1
        a, b = simplify(d.trees.get(cid)), simplify(t)
        if leaves(a) == leaves(b):
            plat["same_course_set"] += 1
        if a == b:
            plat["same_structure"] += 1
        elif len(plat["examples"]) < 8:
            plat["examples"].append(dict(course=cid, ours=repr(a)[:160], ucsbplat=repr(b)[:160], text=norm_text(ours)[:160]))
    out = dict(sample_size=len(sample), seed=11, catalog_as_of=json.loads((C.REPORTS / "pipeline.json").read_text())["catalog_stage"].get("as_of"),
               live_catalog=cat, ucsbplat=plat)
    (C.REPORTS / "external_checks.json").write_text(json.dumps(out, indent=1))
    print(json.dumps({k: (v if k not in ("live_catalog", "ucsbplat") else {a: b for a, b in v.items() if a != "examples"}) for k, v in out.items()}, indent=1))


if __name__ == "__main__":
    main()
