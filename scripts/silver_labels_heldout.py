"""Held-out silver labels (100 strings, seed 21, disjoint from the 150 development strings).

Written by an LLM from the text alone, without looking at the parser's output on these strings. Same conventions as scripts/silver_labels.py.

    python scripts/sample_gold.py --n 100 --seed 21 --out data/test_prereqs_todo.json --exclude data/gold_prereqs_todo.json
    python scripts/silver_labels_heldout.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from silver_labels import AP, CONSENT, MAJ, STAND, A, OR_, c, many, x  # noqa: E402

CC = dict(cc=True)
L: dict[int, object] = {
    0: x("graduate students must have completed no more than one year of coursework"),
    1: A(x("enrollment by audition"), x("upper-division students")),
    2: A(STAND, c("WRIT 2", g="B-"), c("WRIT 50", g="B-")),
    3: c("CMPSC 170"),
    4: OR_(c("PORT 106B"), x("concurrent attendance")),
    5: A(c("PSTAT 207A", eq=True), c("PSTAT 207B", eq=True), c("PSTAT 220A", eq=True)),
    6: OR_(*many("MATH", ["3A", "3B", "3BI", "3C", "4A", "4AI", "4B", "4BI", "5A", "5AI", "6A", "6AI", "6B"], cc=True)),
    7: c("JAPAN 120B", g="C", eq=True),
    8: c("ARB 10Y"),
    9: A(c("RG ST 10E", eq=True), c("RG ST 140A", cc=True)),
    10: c("GEOG 115B", g="C"),
    11: OR_(c("SPAN 3", g="C"), c("SPAN 3SS", g="C"), c("SPAN 3HY", g="C"), x("AP Spanish Language score of 3"), x("AP Spanish Language & Culture score of 3")),
    12: c("ME 15"),
    13: A(c("PSY 1"), c("SHS 50")),
    14: A(x("in residence as a Classics major for two quarters"), x("GPA of 3.6 in the major"), x("approval of the department chair")),
    15: A(c("ENGR 13A"), x("participation in the INSPIRE freshmen program")),
    16: A(c("MUS 209LA"), c("MUS 209LB")),
    17: A(OR_(c("MATH 4B", g="C"), c("MATH 5A", g="C")), MAJ),
    18: A(c("INT 176"), STAND, CONSENT),
    19: A(c("COMM 204A"), x("graduate standing")),
    20: x("first-year BMSE graduate students only"),
    21: None,
    22: c("SPAN 3", eq=True),
    23: c("ESM 219", cc=True),
    24: OR_(c("POL S 12"), c("AS AM 1"), c("AS AM 2")),
    25: A(c("CHEM 1A", g="C"), c("CHEM 1B", g="C"), c("CHEM 1C", g="C"), c("MCDB 1A", g="C"), c("MCDB 1B", g="C"), c("EEMB 2", g="C"),
          x("upper-division standing in EEMB or MCDB"), CONSENT),
    26: c("FAMST 96"),
    27: A(c("MCDB 1A", g="C-"), c("EEMB 2", g="C-"), c("MCDB 1B", g="C-"), c("EEMB 3", g="C-")),
    28: OR_(c("HEB 6"), x("fluency with departmental approval")),
    29: c("PHYS 215C"),
    30: A(c("ENGR 3"), MAJ),
    31: c("JAPAN 145"),
    32: c("SPAN 1", g="C"),
    33: A(c("MATH 4A"), c("MATH 4B"),
          OR_(A(c("PHYS 7A", cc=True), c("PHYS 7B", cc=True)), A(c("PHYS 1", cc=True), c("PHYS 2", cc=True), c("PHYS 3", cc=True)),
            A(c("PHYS 21", cc=True), c("PHYS 22", cc=True), c("PHYS 23", cc=True)),
            A(c("PHYS 6A", cc=True), c("PHYS 6B", cc=True), c("PHYS 6C", cc=True)))),
    34: c("GEOL 3", cc=True),
    35: c("ENGL 39", cc=True),
    36: c("CHIN 122A", eq=True),
    37: OR_(A(c("KOR 1"), c("KOR 2")), A(c("KOR W 1"), c("KOR W 2"))),
    38: A(x("limited to CCSP students"), CONSENT, c("CNCSP 271AF"), c("CNCSP 271AW")),
    39: A(c("DANCE 50"), c("DANCE 51"), c("DANCE 151A"), c("DANCE 167A")),
    40: A(c("ANTH 3"), x("not open to freshmen")),
    41: OR_(c("PHIL 100A"), c("PHIL 100B"), c("PHIL 100D"), c("PHIL 100E")),
    42: OR_(c("C LIT 260"), x("approval of the emphasis adviser")),
    43: A(c("ART 22"), c("ART 7D"), OR_(c("ART 1A"), STAND, x("instructor approval"))),
    44: A(c("ED 214A"), c("ED 214B"), c("ED 214C"), c("ED 216A")),
    45: c("GER 6", eq=True),
    46: OR_(A(c("HIST 2A"), c("HIST 2B"), c("HIST 2C")), c("HIST 80"),
          A(OR_(c("HIST 184A"), c("CHIN 184A")), OR_(c("HIST 184B"), c("CHIN 184B"))),
          A(OR_(c("HIST 185A"), c("CHIN 185A")), OR_(c("HIST 185B"), c("CHIN 185B"))), A(c("EACS 4A"), c("EACS 4B"))),
    47: c("ENV S 40", cc=True),
    48: A(c("MAT 276LA"), c("MAT 276LB"), c("MAT 276LC")),
    49: OR_(c("HIST 8"), c("HIST 49A"), c("HIST 49B"), STAND),
    50: OR_(c("MARINCS 100A"), CONSENT),
    51: A(OR_(c("FEMST 195HA"), c("FEMST 195HB")), STAND),
    52: c("PHYS CS 31"),
    53: OR_(c("LING 106"), x("instructor permission")),
    54: A(OR_(c("FR 6"), c("FR 8C")), x("good proficiency in spoken French")),
    55: c("LATIN 102", eq=True),
    56: OR_(c("BIOE 220A"), CONSENT),
    57: A(x("consent of instructor for non-majors"), OR_(c("CHEM 1B"), c("CHEM 2B"), x("a Pass with 3.0 units earned in CHEM CS 11B"))),
    58: A(OR_(c("CH E 170"), c("CH E 107"), c("MCDB 1A")), CONSENT),
    59: A(c("W L CS 170A"), CONSENT),
    60: A(CONSENT, STAND, x("completion of 2 upper-division courses in Greek")),
    61: A(c("PSY 102"), MAJ),
    62: c("RUSS 2", eq=True),
    63: OR_(c("ITAL 6"), x("consent of department")),
    64: OR_(c("WRIT 2"), c("WRIT 2E"), c("WRIT 2LK")),
    65: A(OR_(c("POL S 7"), c("GLOBL 2")), STAND),
    66: c("MATRL 215A"),
    67: A(c("KOR 1"), c("KOR 2"), c("KOR 3"), c("KOR 4")),
    68: A(*many("ECON", ["210A", "210B", "210C", "210D", "249"]), c("MATH 118A"), c("MATH 118B"), c("MATH 118C")),
    69: A(c("MS 133"), x("senior standing")),
    70: A(CONSENT, c("ARTHI 6K", cc=True)),
    71: c("PHIL 31"),
    72: c("THTR 152D"),
    73: OR_(c("PER 157B"), x("instructor approval")),
    74: A(c("CHEM 1A"), c("CHEM 1B")),
    75: A(c("BL ST 4", cc=True), CONSENT),
    76: x("graduate standing"),
    77: A(c("MCDB 101A"), c("MCDB 101B"), c("MCDB 101C"), c("MCDB 108A"), c("MCDB 108B"), c("MCDB 108C")),
    78: A(c("ENV S 2"), OR_(c("MATH 2A"), c("MATH 3A"), c("MATH 34A"), c("ENV S 25")),
          OR_(c("EARTH 1"), c("EARTH 2"), c("EARTH 4"), c("EARTH 20"), c("GEOG 3"), c("GEOG 4"))),
    79: A(x("a lower-division Asian American Studies course"), x("2 upper-division courses"), STAND),
    80: A(c("EEMB 142A", eq=True), c("EEMB 142B", eq=True), c("EEMB 142C", eq=True),
          OR_(A(c("MATH 3A", eq=True), c("MATH 3B", eq=True)), A(c("MATH 34A", eq=True), c("MATH 34B", eq=True)))),
    81: OR_(c("GEOG 3", eq=True), c("GEOG 3A", eq=True), c("GEOG 3B", eq=True), c("GEOG 4", eq=True)),
    82: A(c("LING 20", cc=True), c("LING 106", cc=True)),
    83: c("SOC 236"),
    84: x("completion of units of theory/research, methods and elective courses"),
    85: OR_(c("WRIT 2"), c("WRIT 50"), c("WRIT 109"), c("ENGL 10"), STAND),
    86: c("RG ST 65D"),
    87: A(c("HIST 4C", cc=True), CONSENT, x("honors standing")),
    88: A(c("ECON 245A"), c("ECON 245B"), CONSENT, x("second year PhD graduate student standing")),
    89: c("POL S 204"),
    90: c("HEB 2", eq=True),
    91: OR_(A(c("MUS 209LA"), c("MUS 209LB"), c("MUS 209LC")), A(c("MUS 209IA"), c("MUS 209IB"), c("MUS 209IC"))),
    92: c("JAPAN 144"),
    93: A(c("PSTAT 197A"), c("PSTAT 197B"), CONSENT, STAND),
    94: A(c("ME 230"), c("ME 275", cc=True)),
    95: OR_(c("BIOE 120A"), c("ENGR 120A"), CONSENT),
    96: OR_(c("WRIT 2"), x("instructor consent")),
    97: A(OR_(c("CNCSP 250"), CONSENT), x("limited to CCSP students only")),
    98: x("two courses from Philosophy 100A, 100B, 100C, 100D, 100E or 100F"),
    99: A(c("CH E 120A"), c("CH E 120B"), c("CH E 120C"), c("CH E 140A")),
}
_ = AP

if __name__ == "__main__":
    todo = json.loads((ROOT / "data/test_prereqs_todo.json").read_text())
    assert len(todo) == 100 and set(L) == {t["id"] for t in todo}, "labels must cover every sampled id exactly once"
    out = [{"id": t["id"], "course_id": t["course_id"], "text": t["text"], "tree": L[t["id"]]} for t in todo]
    (ROOT / "data/silver_prereqs_heldout.json").write_text(json.dumps(out, indent=1))
    print(f"wrote {len(out)} held-out silver labels")
