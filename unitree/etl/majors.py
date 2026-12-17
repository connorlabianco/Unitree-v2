"""Major requirements from the catalog's structured program data (Coursedog `requisitesSimple`).

Reads the structured requirement rules that the catalog itself renders.

Requirement tree (JSON), per major:
  {"type":"all_of","items":[...]}
  {"type":"slots","name":..,"slots":[[alt,alt],[course],...]}     every slot needs one of its courses
  {"type":"choose","name":..,"n":k,"unit":"courses"|"credits","pool":[course,...]}
  {"type":"any_of","name":..,"need":k,"options":[tree,...]}       complete `need` of the options
  {"type":"unsupported","name":..,"kind":..,"reason":..}          courseSets / freeform / unlisted pools
A major is `complete` only if its tree contains no `unsupported` node and every course reference
resolved; otherwise `partial` (supported part still usable) or `failed` (nothing parseable)."""
from __future__ import annotations

import json
import re

import pandas as pd
import requests

from .. import config as C
from ..ids import squash
from ..logutil import log, record, stage
from .http import cached_json

PROG_URL = f"{C.COURSEDOG_BASE}/cm/ucsb/programs/search/$filters"
CRS_URL = f"{C.COURSEDOG_BASE}/cm/ucsb/courses/search/%24filters"
HDR = {"Origin": "https://catalog.ucsb.edu", "Referer": "https://catalog.ucsb.edu/", "Content-Type": "application/json"}
PROG_BODY = {"condition": "AND", "filters": [
    {"condition": "and", "filters": [
        {"id": "WkuYh-program", "name": "WkuYh", "inputType": "boolean", "group": "program", "type": "is",
         "value": True, "customField": True},
        {"id": "status-program", "name": "status", "inputType": "select", "group": "program", "type": "is", "value": "Active"}]},
    {"condition": "AND", "filters": [{"group": "program", "id": "type-program", "inputType": "select",
                                      "name": "type", "type": "is", "value": "Bachelor's Degree"}]}]}
OPAQUE = re.compile(r"^[A-Za-z0-9]{20}$")


def fetch_programs() -> list[dict]:
    d = cached_json(C.RAW / "coursedog_programs", PROG_URL, method="POST", body=PROG_BODY, headers=HDR,
                    params={"catalogId": C.COURSEDOG_CATALOG_ID, "skip": "0", "limit": "999",
                            "sortBy": "catalogDisplayName,transcriptDescription,longName,name"})
    return d["data"]


def group_id_to_code(gid: str) -> str | None:
    """Opaque course-group ids in requirement rules -> course code (cached catalog lookup)."""
    b = {"condition": "AND", "filters": [{"id": "x", "condition": "and", "filters": [
        {"id": "courseGroupId-course", "condition": "field", "name": "courseGroupId", "inputType": "text",
         "group": "course", "type": "is", "value": gid}]}]}
    try:
        d = cached_json(C.RAW / "coursedog_groupid", CRS_URL, method="POST", body=b, headers=HDR,
                        params={"catalogId": C.COURSEDOG_CATALOG_ID, "skip": 0, "limit": 5,
                                "columns": "code,subjectCode,courseNumber,courseGroupId"})
    except requests.RequestException:
        return None
    rows = d.get("data") or []
    return squash(f"{rows[0]['subjectCode']} {rows[0]['courseNumber']}") if rows else None


class Ctx:
    def __init__(self, known: set[str]):
        self.known, self.unresolved, self.missing, self.opaque_resolved = known, 0, set(), 0

    def code(self, c: str) -> str | None:
        c = c.strip()
        if OPAQUE.match(c):
            r = group_id_to_code(c)
            if r is None:
                self.unresolved += 1
                return None
            self.opaque_resolved += 1
            c = r
        c = squash(c)
        if c not in self.known:
            self.missing.add(c)
        return c


def _slots(value: dict, ctx: Ctx) -> list[list[str]] | None:
    """values: [{'value':[codes], 'logic':'or'|'and'}]; 'or' = alternatives in one slot, 'and' = each code its own slot."""
    slots = []
    for item in value.get("values", []):
        codes = [ctx.code(c) for c in item.get("value", [])]
        if any(c is None for c in codes):
            return None
        if item.get("logic") == "or" or len(codes) == 1:
            slots.append(codes)
        else:
            slots.extend([[c] for c in codes])
    return slots


def parse_rule(r: dict, ctx: Ctx) -> dict:
    cond, name = r.get("condition"), (r.get("name") or "").strip()
    v = r.get("value")
    unsup = lambda reason: {"type": "unsupported", "name": name, "kind": cond, "reason": reason}  # noqa: E731
    if cond in ("allOf", "anyOf", "numberOf"):
        subs = [parse_rule(s, ctx) for s in r.get("subRules", [])]
        if not subs:
            return unsup("no subRules")
        if cond == "allOf":
            return {"type": "all_of", "name": name, "items": subs}
        need = r.get("restriction") or r.get("number") or 1
        return {"type": "any_of", "name": name, "need": int(need), "options": subs}
    if cond == "freeformText":
        return unsup("freeform text")
    if not isinstance(v, dict):
        return unsup("no value")
    if v.get("condition") != "courses":
        return unsup(f"value kind {v.get('condition')}")  # courseSets / none: pools not enumerable
    slots = _slots(v, ctx)
    if slots is None:
        return unsup("unresolved course id")
    pool = [c for s in slots for c in s]
    if cond == "completedAllOf":
        return {"type": "slots", "name": name, "slots": slots}
    if cond == "completedAnyOf":
        return {"type": "choose", "name": name, "n": 1, "unit": "courses", "pool": pool}
    if cond == "completedAtLeastXOf":
        if r.get("credits") and not r.get("restriction"):
            return {"type": "choose", "name": name, "n": float(r["credits"]), "unit": "credits", "pool": pool}
        return {"type": "choose", "name": name, "n": int(r.get("restriction") or 1), "unit": "courses", "pool": pool}
    if cond == "minimumCredits":
        return {"type": "choose", "name": name, "n": float(r.get("credits") or 0), "unit": "credits", "pool": pool}
    if cond == "completeVariableCoursesAndVariableCredits":
        return {"type": "choose", "name": name, "n": float(r.get("minCredits") or 0), "unit": "credits",
                "pool": pool, "min_courses": int(r.get("minCourses") or 0)}
    return unsup(f"unknown rule {cond}")


def count_unsupported(t: dict) -> list[dict]:
    if t["type"] == "unsupported":
        return [t]
    kids = t.get("items") or t.get("options") or []
    return [u for k in kids for u in count_unsupported(k)]


def flatten(major_id: str, group: str, t: dict, rid: str, rows: list[dict]) -> None:
    if t["type"] in ("all_of", "any_of"):
        for i, k in enumerate(t.get("items") or t.get("options")):
            flatten(major_id, group, k, f"{rid}.{i}", rows)
    elif t["type"] == "slots":
        for si, s in enumerate(t["slots"]):
            for c in s:
                rows.append(dict(major_id=major_id, group_name=group, rule_id=rid, rule_name=t["name"],
                                 rule_kind="all", need=None, slot=si, course_id=c))
    elif t["type"] == "choose":
        for c in t["pool"]:
            rows.append(dict(major_id=major_id, group_name=group, rule_id=rid, rule_name=t["name"],
                             rule_kind="choose_n" if t["unit"] == "courses" else "choose_credits",
                             need=t["n"], slot=0, course_id=c))


def stage_majors() -> dict:
    with stage("majors_stage"):
        progs = fetch_programs()
        known = set(pd.read_parquet(C.STAGED / "catalog_courses.parquet").course_id)
        majors, reqs = [], []
        for p in progs:
            ctx = Ctx(known)
            groups = [g for g in (p.get("requisites") or {}).get("requisitesSimple", [])
                      if g.get("type") == "Completion Requirement"]
            mid = squash(p.get("code") or p["id"]).replace(" ", "_")
            tree_items, unsup, nrules = [], [], 0
            for g in groups:
                gname = (g.get("name") or "").strip()
                for i, r in enumerate(g.get("rules", [])):
                    nrules += 1
                    t = parse_rule(r, ctx)
                    t.setdefault("group", gname)
                    tree_items.append(dict(t, group=gname))
                    unsup += count_unsupported(t)
                    flatten(mid, gname, t, f"{r.get('id', i)}", reqs)
            if not nrules:
                status, note = "failed", "no structured requirement rules in catalog"
            elif unsup or ctx.unresolved:
                reasons = sorted({u["reason"] for u in unsup} | ({"unresolved course id"} if ctx.unresolved else set()))
                status, note = "partial", "; ".join(reasons)
            else:
                status, note = "complete", None
            majors.append(dict(major_id=mid, name=(p.get("name") or "").strip(),
                               college=(p.get("college") or "").strip(), parse_status=status, parse_note=note,
                               n_rules=nrules, n_unsupported=len(unsup) + ctx.unresolved,
                               requirements=json.dumps({"type": "all_of", "items": tree_items}),
                               missing_courses=sorted(ctx.missing)))
        mdf = pd.DataFrame(majors)
        mdf = mdf.drop_duplicates("major_id")
        rdf = pd.DataFrame(reqs).drop_duplicates(["major_id", "rule_id", "slot", "course_id"])
        mdf.to_json(C.STAGED / "majors.json", orient="records")
        rdf.to_parquet(C.STAGED / "major_requirements.parquet")
        st = mdf.parse_status.value_counts().to_dict()
        reasons = {}
        for n in mdf[mdf.parse_status != "complete"].parse_note.dropna():
            for x in n.split("; "):
                reasons[x] = reasons.get(x, 0) + 1
        miss = sum(len(m) for m in mdf.missing_courses)
        record("majors_stage", programs=len(progs), **{f"majors_{k}": int(v) for k, v in st.items()},
               failure_reasons=reasons, requirement_rows=len(rdf), course_refs_not_in_catalog=int(miss))
        log.info("majors: %s reasons=%s", st, reasons)
        return st


if __name__ == "__main__":
    stage_majors()
