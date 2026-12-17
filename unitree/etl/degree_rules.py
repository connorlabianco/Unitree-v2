"""Readings of catalog rules that are written as prose or whose structure does not match their own description.

Each entry is keyed by the catalog's rule id and follows the official sheet's wording, quoted or paraphrased beside it."""
from __future__ import annotations

from ..ids import split_id


def n(count, *rules, only=None, not_=None, **kw):
    """count courses from the courses listed under the given rules"""
    return lambda r: dict(t="n", n=count, pool=r.share(_union(r, rules, only, not_)), **kw)


def u(units, *rules, only=None, not_=None, **kw):
    """units from the courses listed under the given rules"""
    return lambda r: dict(t="u", n=units, pool=r.share(_union(r, rules, only, not_)), **kw)


def subject(units, subj, lo=100, hi=199, t="u", **kw):
    """units (or courses, t='n') from every course of a subject in a number range"""
    def f(r):
        ids = [c for c in r.known if split_id(c)[0] == subj and lo <= int("".join(ch for ch in split_id(c)[1] if ch.isdigit())[:3] or 0) <= hi]
        return dict(t=t, n=units, pool=r.share(ids), **kw)
    return f


def every(*parts, **kw):
    return lambda r: dict(t="all", items=[p(r) for p in parts], **kw)


def either(*parts, need=1, **kw):
    return lambda r: dict(t="any", need=need, options=[p(r) for p in parts], **kw)


def keep(rule):
    """the rule as the catalog states it"""
    return lambda r: r.node(r.rules[rule])


def ask(units, name, ud=True):
    return lambda r: dict(t="ask", units=units, ud=ud, name=name)


def lang(level, name, count=1, subjects=None):
    return lambda r: dict(t="lang", level=level, count=count, name=name, **({"subjects": subjects} if subjects else {}))


def courses(count, *ids, **kw):
    return lambda r: dict(t="n", n=count, pool=list(ids), **kw)


def drop(r):
    return None


def _union(r, rules, only=None, not_=None):
    ids = {c for x in rules for c in r.pool(x)}
    return {c for c in ids if (not only or split_id(c)[0] in only) and (not not_ or split_id(c)[0] not in not_)}


SOC_AREAS = ["GLs72u7L", "cxzt6yAR", "XB3G0gwQ", "QAnDr0ni", "rlDc2Pgd", "ZLENqTN7", "PrkYrrnS", "xXN6qgPL", "FG8cGmeK"]
GLOBL_REGION = "vHBI6lCy"
LAIS_AREAS = ["d9fig1sg", "RepwQkNr", "WgeOCFsg"]
RG_AREAS = ["nqEOPPG6", "GcagBAUQ", "Tymd4XVs", "kKRlxexo"]
EASST = {"A": ["dDqiR5ac", "KVQLyrgr", "r8GO0Mpb", "wP9da8zK", "h0ymTQzF", "gysh4KuK", "XNyCVY19"],
         "B": ["tqCGOGLR", "idKpJnPc", "T4NtKjVA", "ll1MGxMh", "afUoWxYh"]}


def regions(r):
    """Global Studies III: two courses from one region"""
    return dict(t="any", need=1, name="Two courses from one region", options=[
        dict(t="n", n=2, pool=r.share(r.pool(s["id"])), name=(s.get("name") or "").strip()) for s in r.rules[GLOBL_REGION]["subRules"]])


def outside(r):
    """Environmental Studies BS, area C option 1: 16 units from one of the listed departments"""
    return dict(t="any", need=1, name="Outside concentration: 16 units from one department", options=[
        dict(t="u", n=16, pool=r.share(ids)) for ids, _ in r.entries(r.rules["lncJ4CKS"])])


OVERRIDES = {
    # Art, theater and dance
    "Ub87SSVu": u(18, "Ub87SSVu", name="Fourth-year technique"),            # same list and units as the third-year rule
    "OsKmponp": subject(0, "THTR", t="fill", name="Theater electives"),     # "to bring total to at least 68 units"
    # Classics
    "CHEMwjGV": every(n(3, "CHEMwjGV", only={"CLASS"}), n(2, "CHEMwjGV"), name="Five courses, at least three in Classics"),
    # Communication: 40 units, of which up to 8 may come from the list outside the department
    "ChtyZ6ug": every(u(32, "ChtyZ6ug", only={"COMM"}), u(8, "ChtyZ6ug"), name="Upper-division Communication"),
    # Comparative Literature
    "iRmu9f0r": ask(4, "One upper-division literature course from an affiliated department"),
    "NhogYioZ": ask(4, "One upper-division literature course taught in a language other than English"),
    "EZkA34YO": ask(12, "Three upper-division interdisciplinary courses"),
    "OzaMFF6H": drop,                                                       # honors students only
    # Computer Science: 14 courses (56 units), at least 7 in CMPSC. Lists A and B are published by the department
    "uTi3hqSv": every(n(7, "uTi3hqSv", only={"CMPSC"}), n(7, "uTi3hqSv"), name="Major field electives"),
    "ROxznTbp": ask(8, "Science electives, list A (see the department)", ud=False),
    "tspiOj90": ask(12, "Science electives, list B (see the department)", ud=False),
    "FCUBvdEw": ask(8, "Science electives, list A (see the department)", ud=False),
    "hJNOvqil": ask(12, "Science electives, list B (see the department)", ud=False),
    # Earth Science: the two focuses are alternatives
    "PhDAbU9a": either(keep("Egy2LBGZ"), keep("NVyt5pCz"), name="Focus"),
    # East Asian Studies: 36 units, 20 from the department lists (A) and 16 from A or B
    "OMMguOSf": every(u(20, *EASST["A"]), u(16, *EASST["A"], *EASST["B"]), name="Upper-division East Asian Studies"),
    # Environmental Studies
    "mT2wtI9g": drop,
    "xIuyj07O": subject(28, "ENV S", name="B. Environmental Studies electives"),
    "gIg5V2lb": ask(16, "C. Outside concentration: 16 upper-division units from one department"),
    "Fxu3F0Q9": every(u(20, "uP2SP2AI"), u(12, "uP2SP2AI", "NHOvLtNg"), name="B. 32 elective units, 20 from list B-1"),
    "OhDncPXq": outside,
    # Feminist Studies
    "Irgjwvbm": subject(16, "FEMST", name="Feminist Studies electives"),
    # French: 14 units from both lists
    "igbqTL1g": u(14, "igbqTL1g", name="D. Additional upper-division electives"),
    # Geography
    "GXMXK5AH": u(4, "uriPb6YE", "pKgGOSFm", name="A3. Four more units from A1 or A2"),
    "dTi63k67": u(12, "uriPb6YE", "pKgGOSFm", "nFK4RbNj", "XIUOwKz0", name="D. Electives from areas A to C"),
    "YV6kCVjs": either(*[every(n(3, a), n(3, *[b for b in ("pFuFYjPR", "ZJ2FaJTQ", "j9uwHCff") if b != a]))
                         for a in ("pFuFYjPR", "ZJ2FaJTQ", "j9uwHCff")], name="A. Three courses from one concentration and three from the others"),
    "dgiNovoS": n(1, "dgiNovoS", name="C. Human Geography"),
    "dUTmtJRd": u(4, "PZIASev0", "dgiNovoS", name="D. Four more units from B or C"),
    "MozAUEyb": n(1, "MozAUEyb", name="E. Integrative and Regional Geography"),
    # Global Studies
    GLOBL_REGION: regions,
    # History: 36 elective units; the breadth rules may be met by the same courses
    "IV5SI2SX": every(subject(36, "HIST", name="36 units of History electives"),
                      lambda r: dict(r.node(r.rules["kH6TTx9i"]), overlay=True),
                      lambda r: dict(t="any", need=4, name="Courses in four of six regions", overlay=True, options=[
                          dict(t="n", n=1, pool=r.share(r.pool(s["id"])), overlay=True, name=(s.get("name") or "").strip()) for s in r.rules["mUyl0qtP"]["subRules"]]),
                      name="B. Electives"),
    "bwONV6Bt": u(36, "T3hZ9BuY", name="B. 36 units of History (check the region and pre-1800 split with the department)"),
    # Interdisciplinary Studies
    "kHPZm81Z": ask(0, "Lower-division courses set by each of the three departments", ud=False),
    # Language, Culture and Society
    "Rr4fmkub": n(2, "Rr4fmkub", name="D. Electives"),
    # Latin American and Iberian Studies: 16 units from one area, 16 from the other two
    "sQ7z3891": lang(3, "Spanish or Portuguese through level 3", subjects=["SPAN", "PORT"]),
    "ZFjcfpZk": either(*[every(u(16, a), u(16, *[b for b in LAIS_AREAS if b != a])) for a in LAIS_AREAS], name="B and C. 16 units in one area, 16 in the others"),
    "O1EcY0yd": drop,
    # Mathematics: the Math 2 series needs both courses, as in the Math 3 series
    "KZjkhm03": either(every(courses(1, "MATH 2A"), courses(1, "MATH 2B")), every(courses(1, "MATH 3A"), courses(1, "MATH 3B")), name="Calculus"),
    "MXYOTfiO": either(every(courses(1, "MATH 2A"), courses(1, "MATH 2B")), every(courses(1, "MATH 3A"), courses(1, "MATH 3B")), name="Calculus"),
    # Music
    "Kolu2MTS": courses(2, "MUS A 40B", name="Two quarters of Music A 40B"),
    "Lp0iucw9": courses(1, "MUS A 140B", name="Music A 140B"),
    "GBBlQ6j9": lang(3, "German, French or Italian through level 3", subjects=["GER", "FR", "ITAL"]),
    # Psychological and Brain Sciences: 16 units from three lists combined
    "kZfnMTAk": u(16, "kZfnMTAk", name="D. 16 more units"),
    # Religious Studies
    "U7GWBG0j": every(n(1, "vbR3vjBg"), n(1, "u1ttt9jj"), name="One course from area A and one from area B"),
    "TkDgd5mw": either(*[every(n(3, a), n(2, b), n(1, *RG_AREAS)) for a in RG_AREAS for b in RG_AREAS if a != b],
                       name="A. Six courses, three in one area and two in another"),
    # Sociology: two courses from one area, two from the others
    "vzTcaQCk": either(*[n(2, a) for a in SOC_AREAS], name="Two courses from one subject area"),
    "fRBhA42I": n(2, *SOC_AREAS, name="Two more courses from the subject areas"),
    # Spanish
    "q5plI2h7": u(16, "fKhaZQII", "R6k3TuTL", "m3Wwlu5e", "sybGEHTf", name="G. Four more courses from areas C to F"),
}

# Units in the upper-division major, where the sheet's text does not state them in a form the reader finds.
TOTALS = {"BFATHTR ACTING": 68, "BA GEOG": 40, "BA GEOG GEOGISCI": 40}

# Units needed to graduate where a College of Engineering major needs more than 180 (GEAR 2026-27).
GRAD_UNITS = {"BS CHEME": 187, "BS CMPEN": 191, "BS EE": 189}

# The course that completes level 3 and level 6 of each language.
LANGUAGE = {
    3: ["SPAN 3", "FR 3", "GER 3", "ITAL 3", "PORT 3", "CHIN 3", "JAPAN 3", "KOR 3", "RUSS 3", "HEB 3", "LATIN 3", "GREEK 3", "ARB 10C", "PER 57C", "RG ST 10C", "RG ST 65C", "RG ST 30C"],
    6: ["SPAN 6", "FR 6", "GER 6", "ITAL 6", "PORT 6", "CHIN 6", "JAPAN 6", "KOR 6", "RUSS 6", "HEB 6", "ARB 10F", "PER 57F", "RG ST 10F", "RG ST 65F"],
}
