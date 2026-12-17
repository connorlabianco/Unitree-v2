"""Degree requirements for the full-degree planner: major sheets with named course lists resolved, GE tags, registration limits
and dormant courses, all from the public UCSB catalog.

    python -m unitree.etl.degrees

Writes site/data/degrees.json. No database or API key is needed. Corrections to individual catalog rules are in degree_rules.py.

Requirement nodes (read by site/degree.js):
  {"t": "req", "slots": [[ids], ...]}          one course from every slot
  {"t": "n",   "n": 2, "pool": P}              n courses from the pool
  {"t": "u",   "n": 12, "pool": P, "min": 3}   n units from the pool, and at least min courses
  {"t": "fill", "pool": P}                     whatever is missing from the section's stated unit total
  {"t": "all", "items": [...]}, {"t": "any", "need": 1, "options": [...]}
  {"t": "do",  "name": ...}                    a milestone that is not a course (audition, recital, portfolio)
  {"t": "ask", "units": 8, "ud": true}         the sheet names no courses; the student chooses with an advisor
Course rows: g general areas, s special areas, only/no majors that may or may not register, x courses that block credit, d dormant,
t topics course, v unit range, q quarters it has usually run in, n mean class size.
A pool is a list of course ids or the name of a shared list in "lists". "overlay": true marks a requirement whose courses may also
count elsewhere in the same major."""
from __future__ import annotations

import datetime as dt
import html
import json
import re

import pandas as pd
import requests

from .. import config as C
from ..ids import QNUM, level_band, make_id, normalize_padded, split_id, squash
from ..logutil import log
from . import catalog
from .http import cached_file, cached_json
from .majors import OPAQUE, fetch_programs, group_id_to_code

OUT = C.ROOT / "site" / "data" / "degrees.json"
SETS_URL = f"{C.COURSEDOG_BASE}/cm/ucsb/courseSets"
COLLEGES = {"College of Letters and Science": "LS", "L&S": "LS", "College of Engineering": "ENGR", "College of Creative Studies": "CCS"}
DEGREES = {"BA": "BA", "BS": "BS", "BFA": "BFA", "BFATHTR": "BFA", "BFADANCE": "BFA", "BM": "BM"}
TOTAL = re.compile(r"(\d+)(?:\s*[-–]\s*\d+)?\s*(?:UD|upper[- ]division)(?: [A-Za-z]+){0,3} units?\b[^.]{0,20}?(?:\bare\b|\brequired\b|\bof history\b|$)", re.I)
HEADER = re.compile(r"units? (are )?required|^note\b|^recommended", re.I)
MILESTONE = re.compile(r"successful completion|audition|recital|portfolio", re.I)
WORD = {"third": 3, "sixth": 6, "six": 6, "3": 3, "1-6": 6, "level 3": 3}


def plain(s) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s if isinstance(s, str) else ""))).strip()


def fetch_tags() -> list[dict]:
    """GE areas, registration limits and dormancy for every active course."""
    out, skip = [], 0
    while True:
        d = cached_json(C.RAW / "coursedog_tags", catalog.URL, method="POST", body=catalog.BODY, headers=catalog.HDR, params=dict(
            catalogId=C.COURSEDOG_CATALOG_ID, skip=skip, limit=catalog.PAGE, orderBy="_id", formatDependents="false",
            effectiveDatesRange=f"{catalog.as_of()},{catalog.as_of()}", columns="code,subjectCode,courseNumber,customFields,effectiveStartDate,credits,name"))
        out += d["data"]
        skip += catalog.PAGE
        if skip >= d["listLength"]:
            return sorted(out, key=lambda c: c.get("effectiveStartDate") or "")


def fetch_sets() -> dict:
    """Named course lists by id. Requirement rules refer to a list by its own id or by its group id."""
    d = cached_json(C.RAW / "coursedog_sets", SETS_URL, headers=catalog.HDR)
    return {**{v["courseSetGroupId"]: v for v in d.values() if v.get("courseSetGroupId")}, **d}


def grade_history() -> dict[str, dict]:
    """From the public grade records: quarters a course has usually run in (1 Winter to 4 Fall) and its mean class size since 2021."""
    f = C.RAW / "courseGrades.csv"
    if not f.exists():
        cached_file(f, f"{C.GRADES_BASE}/courseGrades.csv")
    g = pd.read_csv(f, usecols=["course", "quarter", "year", "nLetterStudents", "nPNPStudents"])
    g["id"] = g.course.map(normalize_padded)
    g["q"] = g.quarter.str.strip().str.title().map(QNUM)
    g["n"] = g.nLetterStudents.fillna(0) + g.nPNPStudents.fillna(0)
    t = g.groupby(["id", "year", "q"], as_index=False).n.sum()
    runs = t.groupby(["id", "q"]).size().unstack(fill_value=0)
    share = runs.div(runs.sum(axis=1), axis=0)
    size = t[t.year >= 2021].groupby("id").n.mean()
    return {c: dict(q=[int(q) for q in share.columns if row[q] >= 0.2], n=int(round(size.get(c, 0)))) for c, row in share.iterrows()}


def current_term() -> str:
    today = dt.date.today()
    return f"{today.year}{(today.month - 1) // 3 + 1}"


class Reader:
    """Turns one program's catalog rules into requirement nodes."""

    def __init__(self, sets: dict, known: set[str], overrides: dict):
        self.sets, self.known, self.overrides = sets, known, overrides
        self.lists: dict[str, list[str]] = {}
        self.codes: dict[str, str | None] = {}
        self.rules: dict[str, dict] = {}

    def code(self, c: str) -> str | None:
        c = c.strip()
        if c not in self.codes:
            self.codes[c] = (group_id_to_code(c) if OPAQUE.match(c) else squash(c))
        return self.codes[c]

    def set_ids(self, sid: str) -> list[str]:
        s = self.sets.get(sid) or {}
        ids = {re.sub(r"\s+", " ", c).strip() for c in s.get("dynamicCourseList") or s.get("courseList") or []}
        return sorted(c for c in ids if c in self.known)

    def entries(self, r: dict) -> list[tuple[list[str], str]]:
        """[(course ids, 'and' or 'or')] listed by a rule, with named lists expanded."""
        v = r.get("value")
        if not isinstance(v, dict):
            return []
        out = []
        for item in v.get("values", []):
            if v.get("condition") == "courseSets":
                for sid in item.get("value", []):
                    out.append((self.set_ids(sid), "or"))
            else:
                ids = [self.code(c) for c in item.get("value", [])]
                out.append(([c for c in ids if c], item.get("logic") or "and"))
        return [(ids, logic) for ids, logic in out if ids]

    def pool(self, rid: str) -> list[str]:
        """Every course listed under rule rid."""
        r = self.rules[rid]
        ids = {c for e, _ in self.entries(r) for c in e}
        for s in r.get("subRules") or []:
            ids |= set(self.pool(s["id"]))
        return sorted(ids)

    def share(self, ids) -> list[str] | str:
        """Long pools are stored once and referred to by name."""
        ids = sorted(set(ids))
        if len(ids) < 12:
            return ids
        for name, have in self.lists.items():
            if have == ids:
                return name
        self.lists[f"L{len(self.lists) + 1}"] = ids
        return f"L{len(self.lists)}"

    def choose(self, r: dict, n: int, name: str) -> dict:
        ent = self.entries(r)
        if not ent:
            return dict(t="ask", units=4 * n, name=name)
        if any(logic == "and" and len(ids) > 1 for ids, logic in ent):  # bundles such as lecture + lab count as one choice
            return dict(t="any", need=n, name=name, options=[
                dict(t="req", slots=[[c] for c in ids]) if logic == "and" else dict(t="n", n=1, pool=self.share(ids)) for ids, logic in ent])
        return dict(t="n", n=n, pool=self.share(c for ids, _ in ent for c in ids), name=name)

    def node(self, r: dict) -> dict | None:
        if r["id"] in self.overrides:
            return self.overrides[r["id"]](self)
        cond, name = r["condition"], plain(r.get("name"))
        if section_name(name) in ("Pre-major", "Preparation for the major", "Upper-division major") or re.search(r"units? are required", name):
            name = ""
        text = " ".join(x for x in (plain(r.get("value")), plain(r.get("description"))) if x)
        if cond in ("allOf", "anyOf", "numberOf"):
            kids = [k for k in (self.node(s) for s in r.get("subRules") or []) if k]
            if not kids:
                return None
            if cond == "allOf":
                return dict(t="all", items=kids, name=name)
            return dict(t="any", need=int(r.get("restriction") or r.get("number") or 1), options=kids, name=name)
        if cond == "freeformText":
            if not text or HEADER.search(text) and not re.search(r"additional|elective", text, re.I):
                return None
            if re.search(r"language", text, re.I):
                m = re.search(r"third|sixth|\bsix\b|1-6|\b3\b", text, re.I)
                if m:
                    return dict(t="lang", level=WORD[m.group(0).lower()], count=2 if "TWO" in text else 1, name=f"{name} {text}".strip()[:140])
            if MILESTONE.search(text):
                return dict(t="do", name=text.rstrip(".")[:160])
            return dict(t="ask", units=0, name=f"{name} {text}".strip()[:220])
        if re.search(r"to bring (the )?(total|UD|upper)", text, re.I):
            return dict(t="fill", pool=self.share(self.pool(r["id"])), name=name or "Electives")
        if cond == "completedAllOf":
            slots = []
            for ids, logic in self.entries(r):
                slots += [ids] if logic == "or" else [[c] for c in ids]
            return dict(t="req", slots=slots, name=name) if slots else dict(t="ask", units=4, name=name)
        units = float(r.get("credits") or 0)
        if cond == "minimumCredits" or (cond == "completedAtLeastXOf" and units and not r.get("restriction")):
            pool = [c for ids, _ in self.entries(r) for c in ids]
            return dict(t="u", n=units, pool=self.share(pool), name=name) if pool else dict(t="ask", units=units, name=f"{name} {plain(r.get('description'))}".strip()[:220])
        if cond == "completeVariableCoursesAndVariableCredits":
            return dict(t="u", n=float(r.get("minCredits") or 0), min=int(r.get("minCourses") or 0), pool=self.share(self.pool(r["id"])), name=name)
        if cond in ("completedAnyOf", "completedAtLeastXOf"):
            return self.choose(r, int(r.get("restriction") or 1), name)
        raise ValueError(f"unknown rule {cond}")

    def index(self, rules: list[dict]) -> None:
        for r in rules:
            self.rules[r["id"]] = r
            self.index(r.get("subRules") or [])


def languages(known: set[str], dormant: set[str]) -> dict[int, list[str]]:
    """The first-year (level 3) and second-year (level 6) course of each language taught at UCSB."""
    from .degree_rules import LANGUAGE
    return {lv: [c for c in ids if c in known and c not in dormant] for lv, ids in LANGUAGE.items()}


def expand_language(n, langs) -> dict | list:
    if isinstance(n, list):
        return [expand_language(x, langs) for x in n]
    if not isinstance(n, dict):
        return n
    if n.get("t") == "lang":
        pool = [c for c in langs[n["level"]] if not n.get("subjects") or split_id(c)[0] in n["subjects"]]
        return dict(t="n", n=n.get("count", 1), pool=pool, name=n["name"], lang=1)
    return {k: expand_language(v, langs) if k in ("items", "options") else v for k, v in n.items()}


def section_name(name: str) -> str:
    """One spelling for the headings that nearly every sheet shares; other headings keep their own words."""
    k = re.sub(r"[^a-z]", "", name.lower())
    if re.fullmatch(r"(i+|iv|v)?premajor(requirements?)?", k):
        return "Pre-major"
    if re.fullmatch(r"(i+|iv|v)?preparation(forthemajor)?", k):
        return "Preparation for the major"
    if re.match(r"u+pper?divi?sion(major)?", k) and "concentration" not in k:
        return "Upper-division major"
    return name.capitalize() if name.isupper() else name


def section_total(g: dict) -> int | None:
    texts = [plain(g.get("name"))]

    def walk(r):
        texts.extend(plain(r.get(k)) for k in ("name", "value", "description"))
        for s in r.get("subRules") or []:
            walk(s)
    for r in g.get("rules", []):
        walk(r)
    found = [int(m.group(1)) for t in texts for m in TOTAL.finditer(t)]
    return max(found) if found else None


def build() -> dict:
    from .degree_rules import GRAD_UNITS, OVERRIDES, TOTALS
    tags, term, history = fetch_tags(), current_term(), grade_history()
    courses, known, dormant = {}, set(), set()
    for c in tags:
        if not (c.get("subjectCode") or "").strip() or not (c.get("courseNumber") or "").strip():
            continue
        cid, f = make_id(c["subjectCode"], c["courseNumber"]), c.get("customFields") or {}
        known.add(cid)
        dormant.discard(cid)
        hib = str(f.get("hibernateTerm") or "").strip()
        if hib and hib <= term:
            dormant.add(cid)
        lim = str(f.get("MajorLimit") or "")
        lo, hi = catalog._units(c)
        courses[cid] = dict(
            ge=[a for a in f.get("generalSubjectAreas") or [] if a],
            sp=[a for a in f.get("specialSubjectAreas") or [] if a] + (["AMH"] if "AMH" in str(f.get("universityRequirements") or "") else []),
            only=sorted(set(re.findall(r"[+&]([A-Z0-9]+)", lim))), no=sorted(set(re.findall(r"-([A-Z0-9]+)", lim))),
            same=sorted({squash(str(f[k])) for k in f if re.fullmatch(r"clRCourse\d+", k) and f[k] and not f.get("clRThroughYear" + k[9:])}),
            topic=bool(f.get("isThisASuperCourseAaZz")), var=[lo or 1, hi] if hi and hi != lo else [])
    sets, langs = fetch_sets(), languages(known, dormant)
    reader = Reader(sets, known, OVERRIDES)
    majors = []
    for p in fetch_programs():
        code = squash(p.get("code") or p["id"])
        prefix, _, rest = code.partition(" ")
        college = COLLEGES.get((p.get("college") or "").strip(), "LS")
        groups = [g for g in (p.get("requisites") or {}).get("requisitesSimple", []) if g.get("type") == "Completion Requirement" and g.get("rules")]
        for g in groups:
            reader.index(g["rules"])
        sections, tracks = [], []
        for g in groups:
            name = re.sub(r"\s+", " ", plain(g.get("name"))).strip()
            track = re.search(r"concentration\s+(I+)\b", name, re.I)
            ud = bool(re.search(r"up+er|concentration", name, re.I))
            items = expand_language([n for n in (reader.node(r) for r in g["rules"]) if n], langs)
            sec = dict(name=section_name(name), kind="ud" if ud else "prep", items=items)
            total = TOTALS.get(code, section_total(g)) if ud else None
            if total:
                sec["total"] = total
            (tracks if track else sections).append(sec)
        if tracks:  # concentrations are alternatives
            sections.append(dict(name="Upper-division major", kind="ud", items=[dict(t="any", need=1, name="Concentration", options=[
                dict(t="all", items=s["items"], name=s["name"]) for s in tracks])], **({"total": max(s.get("total", 0) for s in tracks)} if any(s.get("total") for s in tracks) else {})))
        m = dict(id=code.replace(" ", "_"), name=plain(p.get("name")), degree=DEGREES.get(prefix, prefix[:2]), college=college,
                 dept=[squash(x) for x in p.get("departments") or []], code=rest.split(" ")[0] if rest else prefix, sections=sections)
        if code in GRAD_UNITS:
            m["units"] = GRAD_UNITS[code]
        if not sections:
            m["reason"] = "The catalog has no structured requirements for this major."
        majors.append(m)
    majors = sorted({m["id"]: m for m in majors}.values(), key=lambda m: m["name"])
    used = {c for s in reader.lists.values() for c in s}

    def walk(n):
        if isinstance(n, dict):
            used.update(c for s in n.get("slots", []) for c in s)
            used.update(n["pool"] if isinstance(n.get("pool"), list) else [])
            for k in ("items", "options", "sections"):
                walk(n.get(k))
        elif isinstance(n, list):
            for x in n:
                walk(x)
    walk(majors)
    rows = {}
    for c, i in sorted(courses.items()):
        if level_band(split_id(c)[1]) == "grad" and c not in used:
            continue
        row = {k: v for k, v in (("g", i["ge"]), ("s", i["sp"]), ("only", i["only"]), ("no", i["no"]), ("x", [c2 for c2 in i["same"] if c2 in courses and c2 != c]),
                                 ("d", int(c in dormant)), ("t", int(i["topic"])), ("v", i["var"]), ("q", history.get(c, {}).get("q")),
                                 ("n", history.get(c, {}).get("n"))) if v}
        if row:
            rows[c] = row
    return dict(term=term, majors=majors, lists=reader.lists, courses=rows)


def main() -> None:
    d = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(d, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    asks: list = []

    def walk(n):
        if n.get("t") == "ask":
            asks.append(n)
        for k in n.get("items", []) + n.get("options", []):
            walk(k)
    for m in d["majors"]:
        for s in m["sections"]:
            for n in s["items"]:
                walk(n)
    log.info("degrees: %d majors (%d without structured requirements), %d shared lists, %d tagged courses, %d advisor-chosen items, %.0f KB",
             len(d["majors"]), sum(not m["sections"] for m in d["majors"]), len(d["lists"]), len(d["courses"]), len(asks), OUT.stat().st_size / 1024)


if __name__ == "__main__":
    try:
        main()
    except requests.RequestException as e:
        raise SystemExit(f"Could not reach the UCSB catalog: {e}") from e
