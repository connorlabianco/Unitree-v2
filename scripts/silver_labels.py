"""Silver labels for prerequisite parsing, written by an LLM, not by a human.

    python scripts/silver_labels.py     # writes data/silver_prereqs.json from data/gold_prereqs_todo.json (ids + text)

Labels for 150 sampled prerequisite strings (stratified by subject, seed 7; see scripts/sample_gold.py), written
without looking at any parser's output, using the conventions below. They are labelled "silver" everywhere they are reported: agreement
with them is agreement with one reader's interpretation, not human-verified accuracy. A person who disagrees with a
label can edit the line below and rerun `python -m unitree.prereq.evaluate`.

Conventions (written before scoring):
  * ';' separates top-level AND clauses. Inside a clause 'and' / ',' mean AND, 'or' means OR, and AND binds tighter than OR.
  * 'A-B-C' series (e.g. 107A-B-C) = AND of the lettered courses. Ranges ('109AA-ZZ', '1-43A') are not enumerable: other.
  * 'or equivalent' sets or_equivalent on every course in that clause; '(may be taken concurrently)' and
    'concurrent enrollment in X' set concurrent on every course in that clause. '(or COURSE)' attaches to the nearest course.
  * 'grade of C or better' -> min_grade 'C' (a 'P or C' wording is recorded as 'C'); 'C-' -> 'C-'.
  * Non-course conditions (consent, standing, major restrictions, GPA, placement, AP/IB scores) are `other` leaves.
    Sentences that are not prerequisites (credit restrictions, 'may be repeated', notes) are omitted; text with no
    prerequisite is `null`.
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def c(cid, g=None, cc=False, eq=False):
    return {"course": cid, "min_grade": g, "concurrent": cc, "or_equivalent": eq}


def x(t):
    return {"other": t}


def A(*a):
    return {"op": "AND", "args": list(a)}


def OR_(*a):
    return {"op": "OR", "args": list(a)}


def many(subj, nums, **kw):
    return [c(f"{subj} {n}", **kw) for n in nums]


CONSENT, STAND, MAJ = x("consent of instructor"), x("upper-division standing"), x("major restriction")
AP = [x("AP 36 >=4"), x("AP 37 >=4"), x("WAIV AW >=1"), x("IB BL >=6"), x("IB E >=6")]

L: dict[int, object] = {
    0: A(c("AS AM 193A"), STAND),
    1: OR_(c("EEMB 137", cc=True), c("EARTH 141", cc=True)),
    2: OR_(c("FAMST 46"), CONSENT),
    3: c("HEB 4", eq=True),
    4: c("HIST 8"),
    5: A(c("ENV S 40"), STAND),
    6: c("LATIN 3", eq=True),
    7: OR_(A(c("JAPAN 144"), c("JAPAN 145")), x("prior approval of instructor")),
    8: A(OR_(c("PHYS 7A"), c("PHYS 2")), c("ME 14", g="C-"), OR_(c("MATH 6B", cc=True), c("MATH 5C", cc=True)), MAJ),
    9: A(STAND, x("completion of 2 upper division EACS courses"), x("one taken with the instructor"), x("GPA 3.5 or higher in those courses")),
    10: STAND,
    11: A(x("one prior course from Writing 105AA-ZZ, 107AA-ZZ or 109AA-ZZ"), STAND, x("admitted to the Professional Writing Minor")),
    12: OR_(c("PORT 1", g="C"), c("PORT 16A", g="C")),
    13: c("MAT 276LB"),
    14: A(c("ESS 47"), c("ESS 101"), c("ESS 149"), x("Exercise Studies 1-43A or 1-43B or 1-43E")),
    15: A(STAND, x("completion of 2 upper-division courses in Renaissance Studies")),
    16: A(c("ANTH 100"), CONSENT),
    17: OR_(c("LING 222"), c("LING 234"), c("LING 235")),
    18: OR_(A(c("CHEM 107A"), c("CHEM 107B"), c("CHEM 107C")), c("CHEM 109A"), A(c("CHEM 109AH"), c("CHEM 109B")),
          A(c("CHEM 109BH"), c("CHEM 109C")), c("CHEM 109CH"), c("CHEM W 109C")),
    19: c("SHS 50"),
    20: OR_(c("PA A 163A"), CONSENT),
    21: A(c("CHEM 109A"), c("CHEM 109B")),
    22: x("graduate students must have completed relevant research"),
    23: c("SPAN 30", cc=True),
    24: A(x("honors standing"), c("ASTRO 1", cc=True)),
    25: A(CONSENT, x("senior standing"), x("major and GPA restriction")),
    26: A(c("ED 214A"), c("ED 214B")),
    27: A(c("COMM 138"), CONSENT, x("senior standing"), MAJ),
    28: A(c("PHYS CS 31"), CONSENT, MAJ),
    29: c("CLASS 50"),
    30: A(c("ENGL 102", cc=True), CONSENT),
    31: A(c("PSY 108"), OR_(c("PSY 111"), c("MCDB 151")), MAJ),
    32: c("POL S 12"),
    33: c("MUS 109LA"),
    34: A(CONSENT, OR_(c("CMPTGCS 1A", cc=True), c("CMPTGCS 1B", cc=True))),
    35: OR_(c("GEOL 128"), CONSENT),
    36: c("GREEK 102", eq=True),
    37: OR_(c("EEMB 25", cc=True), c("MCDB 25", cc=True)),
    38: A(c("FEMST 195HA"), STAND),
    39: c("CHIN 2NH"),
    40: c("PSTAT 120A"),
    41: A(c("CHEM 1C"), c("MARINCS 100A")),
    42: A(c("MCDB 108A"), c("MCDB 108B"), c("MCDB 108C"), OR_(c("CHEM 113A"), c("CHEM 142A"), c("CHEM 142B"), c("CHEM 142C"))),
    43: None,
    44: A(c("RG ST 159A"), c("RG ST 159B"), c("RG ST 159C")),
    45: c("CNCSP 250"),
    46: OR_(A(c("EARTH 104A"), c("EARTH 114"), c("EARTH 115")), x("instructor approval")),
    47: A(c("ART 18"), c("ART 117"), OR_(c("ART 1A"), STAND, x("instructor approval"))),
    48: OR_(c("GEOG 3"), c("GEOG 3A"), c("GEOG 8"), c("EARTH 2"), c("EARTH 3"), c("EARTH 4"), CONSENT),
    49: A(c("DANCE 50"), c("DANCE 51")),
    50: A(c("CH ST 185", cc=True), STAND),
    51: OR_(c("ENGR 220A"), CONSENT),
    52: A(STAND, x("completion of 2 courses in Slavic")),
    53: c("SOC 142"),
    54: c("GER 5", g="C"),
    55: OR_(c("WRIT 2"), c("WRIT 2LK"), c("WRIT 2E"), *AP),
    56: A(c("BL ST 38A", cc=True), CONSENT),
    57: OR_(x("Ling 3C placement"), c("LING 3B", g="C")),
    58: x("completion of units of Theory/Research, Methods and Elective courses"),
    59: OR_(c("ENGR 220B"), CONSENT),
    60: A(c("ECE 162A"), c("ECE 162B")),
    61: c("ARTHI 141G", cc=True),
    62: A(c("CMPSC 40", g="C"), MAJ),
    63: OR_(c("ENGL 117A", cc=True), c("ENGL 117B", cc=True)),
    64: c("KOR 6", eq=True),
    65: A(c("THTR 11C"), c("THTR 151A", cc=True)),
    66: OR_(STAND, x("INT 36AA-ZZ")),
    67: A(OR_(c("FR 50AX", cc=True), c("FR 50BX", cc=True), c("FR 50CX", cc=True)), x("honors students only"), CONSENT),
    68: A(c("ECE 130C"), c("ECE 139")),
    69: c("W L CS 141A"),
    70: A(STAND, x("completion of 2 upper-division courses in Portuguese"), x("consent of department")),
    71: c("EDS 411A"),
    72: A(x("masters level student standing"), c("ECON 205A")),
    73: c("ECON 136C"),
    74: A(c("MS 132"), x("junior standing")),
    75: A(OR_(A(c("ME 103"), c("ME 151B"), c("ME 152A"), c("ME 153")), CONSENT), MAJ),
    76: c("GLOBL 60D"),
    77: c("RUSS 4", eq=True),
    78: A(c("MATH 3A", eq=True), c("MATH 3B", eq=True), c("MATH 3C", eq=True), x("passing score on the statistics assessment")),
    79: c("MUS 25"),
    80: c("PSTAT 120B", g="C"),
    81: c("JAPAN 6", g="C", eq=True),
    82: A(OR_(A(c("MATH 2A", g="C-"), c("MATH 2B", g="C-")), A(c("MATH 3A", g="C-"), c("MATH 3B", g="C-")),
            A(c("MATH 34A", g="C-"), c("MATH 34B", g="C-")), A(c("MATH 34LA", g="C-"), c("MATH 34LB", g="C-"))),
          OR_(c("PSTAT 5A", g="C-"), c("PSTAT 5LS", g="C-"), c("PSTAT 109", g="C-"), c("MATH 4A", g="C-"), c("PSY 5", g="C-"))),
    83: c("CH E 110A"),
    84: OR_(c("HIST 46"), STAND),
    85: A(OR_(c("PHIL 4"), c("PHIL 100A")), OR_(c("PHIL 100B"), c("PHIL 100C"), c("PHIL 100D"), c("PHIL 100E"))),
    86: A(x("consent of instructor for non-majors"), OR_(c("CHEM 1A"), c("CHEM 2A"), x("a Pass with 3.0 units earned in CHEM CS 11A"))),
    87: OR_(c("PHYS 4", cc=True), c("PHYS 24", cc=True)),
    88: OR_(*many("MATH", ["4A", "4AI", "4B", "4BI", "6A", "6B"], g="B")),
    89: A(c("CHEM 150"), c("CHEM 113B", cc=True)),
    90: A(OR_(A(c("CHEM 1A"), c("CHEM 1B")), A(c("CHEM 2A"), c("CHEM 2B"))), OR_(c("CHEM 1C", cc=True), c("CHEM 2C", cc=True)), CONSENT, MAJ),
    91: OR_(A(c("BIOE 210"), c("BIOE 211")), CONSENT),
    92: OR_(c("HIST 2B"), c("HIST 4B"), STAND),
    93: c("GER 95B", eq=True),
    94: c("MAT 276IA"),
    95: A(STAND, x("completion of 2 upper-division courses in Slavic")),
    96: c("RUSS 5", eq=True),
    97: OR_(A(c("ED 221A"), c("ED 221EE")), CONSENT),
    98: x("minimum 3.0 cumulative GPA"),
    99: c("ENV S 127A"),
    100: c("EARTH 114"),
    101: A(c("MCDB 1A", g="C-"), c("MCDB 1B", g="C-"), c("EEMB 2", g="C-"), c("EEMB 3", g="C-")),
    102: OR_(*many("FEMST", [20, 30, 40, 50, 60, 80])),
    103: c("RG ST 70D", eq=True),
    104: c("LING 289A"),
    105: A(c("ME 17", g="C-"), c("ME 103")),
    106: OR_(c("MATRL 276A"), c("IQB 276A")),
    107: c("GREEK 102"),
    108: A(c("PSY 102"), MAJ),
    109: c("GLOBL 60A"),
    110: A(OR_(c("ENGR 120"), c("ENGR 122")),
           OR_(c("WRIT 50", g="B-", eq=True), c("ENGL 10", g="B-"), x("Writing 105*, 107* or 109*"))),
    111: OR_(A(*many("PHYS", ["205", "210A", "210B", "215A", "215B", "215C"])), CONSENT),
    112: A(c("COMM 124"), CONSENT, x("senior standing"), MAJ),
    113: A(c("BL ST 38B", cc=True), CONSENT),
    114: c("GEOL 227", cc=True),
    115: A(c("W L CS 170A"), CONSENT),
    116: A(STAND, CONSENT, x("completion of 2 upper-division courses in Exercise Studies")),
    117: OR_(c("FAMST 46"), CONSENT, STAND),
    118: A(OR_(c("WRIT 50"), c("WRIT 50E")), STAND),
    119: A(c("CLASS 40", cc=True), CONSENT),
    120: OR_(*many("FR", ["104A", "104B", "104C", "104E", "104F"], cc=True, eq=True)),
    121: None,
    122: A(c("SOC 152A"), c("SOC 152B"), CONSENT),
    123: A(x("8 units from Comparative Literature courses numbered 30 to 36"), x("minimum 3.0 cumulative GPA"), CONSENT),
    124: A(c("MS 141"), x("senior standing")),
    125: A(c("DANCE 50"), c("DANCE 51"), c("DANCE 151A")),
    126: A(c("MATH 240A"), c("MATH 240B"), c("MATH 240C")),
    127: A(c("INT 176"), STAND, x("instructor approval")),
    128: c("ASTRO 1"),
    129: OR_(c("ANTH 5"), c("ANTH 7")),
    130: A(c("CH E 230A"), CONSENT),
    131: c("JAPAN 4", g="C", eq=True),
    132: A(x("enrollment by audition"), OR_(c("MUS A 236", cc=True), c("MUS A 237", cc=True), c("MUS A 237M", cc=True))),
    133: c("ECON 136A", cc=True),
    134: x("introductory scientific computing class (e.g. MARINCS 100B)"),
    135: A(c("CMPSC 130A"), OR_(c("CMPSC 154", cc=True), c("ECE 154A", cc=True)), MAJ),
    136: c("ESM 205"),
    137: A(OR_(c("WRIT 2"), c("WRIT 2LK"), c("WRIT 2E"), *AP), STAND),
    138: x("first-year Prebiology majors only"),
    139: A(c("SHS 50"), c("SHS 120"), c("SHS 166"), c("LING 137")),
    140: OR_(A(c("PSTAT 120A", eq=True), c("PSTAT 120B", eq=True), c("MATH 108A", eq=True), x("knowledge of a statistical programming language")), CONSENT),
    141: c("ITAL 6", eq=True),
    142: A(c("ECE 189A", g="C-"), x("senior standing in Computer Engineering, Computer Science or ECE")),
    143: OR_(c("MATRL 100B"), c("MATRL 101")),
    144: c("AS AM 142"),
    145: OR_(c("GEOG 111A"), x("approval by instructor")),
    146: OR_(*many("MATH", ["3C", "4A", "4AI", "6A", "6AI"], g="C")),
    147: A(CONSENT, c("ARTHI 5A", cc=True)),
    148: c("THTR 152C"),
    149: OR_(c("MUS 12"), c("MUS 15")),
}

if __name__ == "__main__":
    todo = json.loads((ROOT / "data/gold_prereqs_todo.json").read_text())
    assert len(todo) == 150 and set(L) == {t["id"] for t in todo}, "labels must cover every sampled id exactly once"
    out = [{"id": t["id"], "course_id": t["course_id"], "text": t["text"], "tree": L[t["id"]]} for t in todo]
    (ROOT / "data/silver_prereqs.json").write_text(json.dumps(out, indent=1))
    print(f"wrote {len(out)} silver labels")
