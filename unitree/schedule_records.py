"""Pure published-schedule record transformations shared by local and cloud collectors."""
from __future__ import annotations

from unitree.ids import level_band, split_id

def lectures(cl: dict) -> list[dict]:
    """Primary sections (the ones students enroll in first) that were not cancelled"""
    out = []
    for s in cl.get("classSections") or []:
        if not str(s.get("section") or "").endswith("00") or (s.get("courseCancelled") or "").strip():
            continue
        who = [i["instructor"].strip() for i in s.get("instructors") or [] if i.get("instructor") and "in charge" in (i.get("functionCode") or "") and "not in charge" not in i["functionCode"]]
        times = [[(t.get("days") or "").replace(" ", ""), t["beginTime"], t["endTime"]] for t in s.get("timeLocations") or [] if t.get("beginTime") and (t.get("days") or "").strip()]
        out.append(dict(who=who, times=times, enrolled=s.get("enrolledTotal") or 0, seats=s.get("maxEnroll") or 0, closed=(s.get("classClosed") or "").strip() == "Y",
                        sections=sum(1 for x in cl["classSections"] if str(x.get("section") or "")[:2] == str(s["section"])[:2]) - 1))
    return out


GE = {"A1", "A2", "B", "C", "D", "E", "F", "G"}


def facts(cl: dict) -> list:
    """[title, units or lowest units, highest units, general areas, special areas]"""
    ge = {(g.get("geCode") or "").strip() for g in cl.get("generalEducation") or [] if (g.get("geCollege") or "").strip() in ("L&S", "UCSB")}
    lo, hi = cl.get("unitsVariableLow"), cl.get("unitsVariableHigh")
    fixed = cl.get("unitsFixed")
    return [(cl.get("title") or "").strip(), fixed if fixed is not None else lo or 0, fixed if fixed is not None else hi or lo or 0, sorted(ge & GE), sorted(ge & {"WRT", "QNT", "NWC", "EUR", "ETH", "AMH"})]


def undergraduate(cid: str) -> bool:
    return level_band(split_id(cid)[1]) in ("lower", "upper")
