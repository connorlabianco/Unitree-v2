"""Held-out 3 silver labels (100 strings, seed 20261217): the untouched evaluation set.

Protocol:
  1. Strings were drawn with scripts/sample_gold.py (seed 20261217, subject round-robin), excluding every string in the
     development set, held-out 1, held-out 2 and the corresponding todo files.
  2. Labels were written by an LLM from the text alone, with NO parser run on these strings and no parser
     output looked at, using the conventions of scripts/silver_labels.py. The parser code (unitree/prereq/rules.py) is
     frozen at the sha256 stored in the metadata.
  3. This file is saved first, then the current parser is scored exactly once. Labels are never edited
     afterwards, and nothing is tuned on this set.

    python scripts/sample_gold.py --n 100 --seed 20261217 --out data/heldout3_todo.json --exclude \
        data/silver_prereqs.json data/silver_prereqs_heldout.json data/gold_prereqs_todo.json \
        data/heldout2_todo.json data/test_prereqs_todo.json
    python scripts/silver_labels_heldout3.py
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from silver_labels import AP, CONSENT, MAJ, STAND, A, OR_, c, x  # noqa: E402

L: dict[int, object] = {
    0: A(c("RUSS 6", eq=True), STAND),
    1: OR_(c("PER 158E"), CONSENT),
    2: OR_(c("FR 101A", cc=True, eq=True), c("FR 101B", cc=True, eq=True), c("FR 101C", cc=True, eq=True)),
    3: c("HIST 224A"),
    4: c("DANCE 47C"),
    5: c("POL S 230", eq=True),
    6: A(c("SOC 103"), c("SOC 104")),
    7: OR_(c("ECE 236"), c("ME 236")),
    8: A(x("residence as a Classics major for at least one full quarter"), x("grade point average of 3.6 or better in the major"),
         x("approval of the department chair")),
    9: c("ARB 10E"),
    10: c("MARINCS 100A"),
    11: OR_(c("PHYS 6C", g="C-"), c("PHYS 7D", g="C-"), c("PHYS 25", g="C-")),
    12: c("PORT 5", g="C"),
    13: OR_(c("GEOG 5"), c("GLOBL 1"), c("GLOBL 2"), c("ENV S 1"), c("ENV S 2"), c("ENV S 3")),
    14: OR_(c("EARTH 1"), c("EARTH 2"), c("GEOG 3B")),
    15: A(c("MS 131"), c("MS 132"), c("MS 133"), x("three quarters of MS 22"),
          x("US Army Officer contracted Qualification and Documentation Requirements")),
    16: c("GREEK 2", g="C"),
    17: OR_(c("CHEM 1A", cc=True), c("CHEM 2A", cc=True)),
    18: A(c("SHS 50"), c("LING 20A")),
    19: OR_(c("CHIN 101A"), c("CHIN 101B"), CONSENT),
    20: OR_(c("RG ST 159F"), CONSENT),
    21: OR_(x("one prior course in philosophy"), c("PHIL 3", cc=True)),
    22: x("undergraduate biochemistry course"),
    23: OR_(c("WRIT 2", eq=True), c("WRIT 50", eq=True)),
    24: A(c("ECON 1"), c("ECON 2"),
          OR_(A(c("MATH 34A"), c("MATH 34B")), A(c("MATH 2A"), c("MATH 2B")), A(c("MATH 3A"), c("MATH 3B")))),
    25: c("PHYS 103", g="C-"),
    26: c("CMPSC 176A"),
    27: A(x("one 1-4 unit Feminist Studies lower division course"), x("consent of instructor and department chair")),
    28: A(c("MCDB 1A", g="C-"), c("EEMB 2", g="C-"), c("MCDB 1B", g="C-"), c("EEMB 3", g="C-"),
          OR_(c("EEMB 144", cc=True), c("EEMB 142B", cc=True))),
    29: A(c("ESM 201", cc=True), c("ESM 203", cc=True), c("ESM 202", cc=True)),
    30: A(c("MUS 11"), x("placement by audition")),
    31: A(OR_(c("CH ST 1A"), c("CH ST 1B"), c("CH ST 1C")),
          x("two upper division courses in Chicana and Chicano Studies"), CONSENT),
    32: A(c("BL ST 1", cc=True), CONSENT),
    33: c("LATIN 3", g="C"),
    34: A(c("ART 7D"), CONSENT),
    35: A(c("MATH 6A", g="C"), c("MATH 8", g="C")),
    36: OR_(c("LING 130"), c("LING 131"), c("LING 132"), c("LING 136"), CONSENT),
    37: c("JAPAN 181"),
    38: A(STAND, x("at least a 3.0 grade-point average for the preceding three quarters"),
          x("completed at least two upper-division courses in Asian American Studies")),
    39: A(c("ENV S 40", cc=True), STAND),
    40: OR_(c("ANTH 3"), c("ANTH 3SS"), c("ANTH 100")),
    41: A(x("enrollment in school psychology credential program"), c("CNCSP 250", g="B")),
    42: OR_(c("ED 217A"), CONSENT),
    43: A(OR_(c("PSY 129"), c("PSY 110A"), c("PSY 130"), c("PSY 110B"), c("PSY 131"), c("PSY 132")), MAJ),
    44: c("KOR 1"),
    45: c("GER 3", g="C"),
    46: A(c("CHEM 1A", eq=True), c("CHEM 1B", eq=True), c("CHEM 1C", eq=True), c("CHEM 109A", eq=True),
          c("MCDB 1A", eq=True), CONSENT),
    47: c("ITAL 6", eq=True),
    48: OR_(c("CHEM 109B", g="B+"), c("CHEM 109BH", g="B")),
    49: c("HEB 5", eq=True),
    50: c("THTR 110C"),
    51: A(c("GLOBL 196A"), c("GLOBL 196B"), CONSENT, x("actively preparing to attend an EAP (Education Abroad Program)")),
    52: A(c("PSTAT 190"), STAND, CONSENT, x("minimum GPA 3.0")),
    53: A(c("PHYS CS 31"), c("PHYS CS 32"), CONSENT),
    # AMBIGUOUS (precedence of 'or' vs 'and'); read as: any one of the courses, and upper-division standing.
    54: A(OR_(c("HIST 8"), c("HIST 9"), c("HIST 151A"), c("HIST 151B"), c("HIST 151C"), c("HIST 154LB"), c("LAIS 100"),
              c("LAIS 101")), STAND),
    55: A(c("FAMST 46"), OR_(c("FAMST 104"), A(c("FAMST 106A"), c("FAMST 106B"))), CONSENT),
    56: A(OR_(c("WRIT 2"), c("WRIT 2E"), c("WRIT 2LK"), *AP), STAND),
    57: OR_(c("SPAN 102L", cc=True), c("SPAN 30", cc=True)),
    58: OR_(A(c("CH E 120A"), c("CH E 120B"), c("CH E 120C")), A(c("ME 151A"), c("ME 151B"), c("ME 152A"))),
    59: OR_(c("FAMST 46"), x("sophomore standing")),
    60: c("ECE 188A", g="C-"),
    61: OR_(c("ENGL 10"), c("WRIT 50"), STAND),
    62: A(c("CH E 10"), c("CH E 110A"), c("CH E 110B"), MAJ),
    63: A(c("THTR 15C"), c("THTR 188S"), c("THTR 110B", cc=True), c("THTR 111B", cc=True), CONSENT),
    64: A(c("AS AM 2", cc=True), CONSENT),
    65: OR_(c("HIST 124A"), c("HIST 124B"), STAND),
    66: x("3 upper division courses in French, including one course from the 104 series and one course from the 101 series"),
    67: c("FEMST 80"),
    68: A(x("4 letter graded units of CMPSC 196"), CONSENT),
    69: OR_(A(c("MATRL 162A"), c("MATRL 162B")), A(c("ECE 162A"), c("ECE 162B"))),
    70: A(OR_(x("Entry Level Writing requirement"), c("LING 12")), x("freshmen only"), MAJ),
    71: A(c("MUS 231", cc=True), CONSENT),
    72: OR_(c("CNCSP 226"), c("CNCSP 227")),
    73: OR_(c("PER 58B"), CONSENT),
    74: A(c("MARINCS 10"), CONSENT),
    75: x("undergraduate course in Physical Chemistry"),
    76: A(c("ME 151B"), c("ME 152A"), c("ME 103"), OR_(c("MATRL 101"), c("MATRL 100C"))),
    77: A(c("ITAL 20X", cc=True), x("honors students only"), CONSENT),
    78: c("POL S 205", eq=True),
    79: c("ARB 10F"),
    80: c("RG ST 30B"),
    81: OR_(x("Linguistics 3C placement"), c("LING 3B", g="C")),
    82: A(x("graduate standing"), c("ED 257A")),
    83: c("ESM 206"),
    84: A(c("PSTAT 120A", g="C"), OR_(c("CMPSC 9", g="C"), c("CMPSC 16", g="C")), c("MATH 4A", g="C")),
    85: A(c("CHEM 125L", cc=True), c("CHEM 142C", cc=True)),
    86: OR_(c("HIST 2A"), c("HIST 2B"), c("HIST 2C"), c("HIST 4A"), c("HIST 4B"), c("HIST 4C"), c("HIST 8"),
            c("HIST 151A"), c("HIST 151B"), c("HIST 151C"), c("HIST 151FQ"), c("HIST 151I"), c("HIST 151R"),
            c("HIST 154DR"), c("HIST 154LA"), c("HIST 154Q"), c("LAIS 100"), c("LAIS 101"), STAND),
    87: A(c("MATH 108A", g="C"), c("MATH 137A", g="C")),
    88: OR_(c("FAMST 46"), STAND, CONSENT),
    89: A(c("ART 18"), OR_(c("ART 1A"), c("ART 7B"), STAND, CONSENT)),
    90: OR_(c("PHYS 105A"), c("PHYS 103"), c("ME 163"), x("upper-division standing in ECE")),
    91: c("EEMB 142A", cc=True),
    92: OR_(c("HIST 80"), STAND),
    93: A(STAND, x("completion of 2 upper-division courses in Japanese"),
          x("at least one of those two courses taken with instructor"), x("GPA 3.5 or higher in those courses")),
    94: c("GEOG 210B"),
    95: A(c("PHYS CS 15A"), CONSENT, MAJ),
    96: OR_(c("PHIL 100B"), c("PHIL 100C"), c("PHIL 100D"), c("PHIL 100E"), x("two upper-division philosophy courses")),
    97: c("RUSS 3", eq=True),
    98: OR_(c("ANTH 2"), c("ANTH 5")),
    99: c("SOC 1"),
}

if __name__ == "__main__":
    todo = json.loads((ROOT / "data/heldout3_todo.json").read_text())
    assert len(todo) == 100 and set(L) == {t["id"] for t in todo}, "labels must cover every sampled id exactly once"
    items = [{"id": t["id"], "course_id": t["course_id"], "text": t["text"], "tree": L[t["id"]]} for t in todo]
    rules_sha = hashlib.sha256((ROOT / "unitree/prereq/rules.py").read_bytes()).hexdigest()
    meta = {"label_source": "silver (LLM-written, not human)", "labeller": "LLM, from the text alone",
            "seed": 20261217, "n": len(items),
            "sampling": "scripts/sample_gold.py --n 100 --seed 20261217, round-robin over subjects, excluding all strings in "
                        "data/silver_prereqs.json, data/silver_prereqs_heldout.json, data/silver_prereqs_heldout2.json and "
                        "the todo files data/gold_prereqs_todo.json, data/heldout2_todo.json, data/test_prereqs_todo.json",
            "written_before_parser_run": "written before the parser was run on these strings; parser code frozen at "
                                         f"the sha256 of unitree/prereq/rules.py ({rules_sha}); labels never edited afterwards",
            "rules_py_sha256": rules_sha,
            "protocol": "labels written from text only; file saved and hashed; parser scored exactly once; no tuning, "
                        "no label or parser edits afterwards (disagreements are listed as future work)",
            "ambiguous_labels": {"54": "'A or B or ... or LAIS 101 and upper division standing' read as (any course) AND standing"},
            "created_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    (ROOT / "data/silver_prereqs_heldout3.json").write_text(json.dumps({"metadata": meta, "items": items}, indent=1))
    print(f"wrote {len(items)} held-out-3 silver labels")
