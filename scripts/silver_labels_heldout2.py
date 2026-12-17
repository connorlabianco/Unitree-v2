"""Held-out 2 silver labels (100 strings, seed 20261216, disjoint from the development set and held-out set 1).

Written by an LLM from the text alone, before the parser was run on these strings. Labels are not edited after scoring. Same conventions as scripts/silver_labels.py.

    python scripts/sample_gold.py --n 100 --seed 20261216 --out data/heldout2_todo.json \
        --exclude data/silver_prereqs.json data/silver_prereqs_heldout.json
    python scripts/silver_labels_heldout2.py
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from silver_labels import CONSENT, MAJ, STAND, A, OR_, c, x  # noqa: E402

L: dict[int, object] = {
    0: A(MAJ, x("2.0 cumulative GPA")),
    1: A(OR_(c("CHEM 1B"), c("CHEM 3B")), c("CHEM 2AL"), c("MATH 6B"), c("PHYS 7B")),
    2: c("ESM 401A"),
    3: c("MARINCS 100A"),
    4: A(c("THTR 10C"), c("THTR 151A", cc=True), CONSENT),
    5: c("AS AM 9", cc=True),
    6: OR_(c("MAT 10"), c("CMPSC 8"), c("CMPSCW 8")),
    7: c("CH ST 1A"),
    8: c("FAMST 96", g="C"),
    9: OR_(c("ANTH 3"), c("ANTH 3SS")),
    10: A(STAND, x("completion of three quarters of the Music 112AB-F series"), CONSENT),
    11: A(OR_(c("CHEM 1C"), c("CHEM 2C"), c("CHEM 3C")),
          OR_(A(c("MATH 2A"), c("MATH 2B")), A(c("MATH 3A"), c("MATH 3B"))),
          c("MATH 6A"),
          OR_(A(c("PHYS 7A"), c("PHYS 7B"), c("PHYS 7C"), c("PHYS 7L")),
              A(c("PHYS 1"), c("PHYS 2"), c("PHYS 3"), c("PHYS 3L"), c("PHYS 4"), c("PHYS 4L")),
              A(c("PHYS 6A"), c("PHYS 6AL"), c("PHYS 6B"), c("PHYS 6BL"), c("PHYS 6C"), c("PHYS 6CL"))),
          OR_(c("CHEM 142A", cc=True), c("CHEM W 142A", cc=True), c("MCDB 108A", cc=True))),
    12: c("GLOBL 60C"),
    13: c("DANCE 171"),
    14: A(c("PHYS 115A", g="C-"), STAND),
    15: A(c("ME 14"), c("ME 152A")),
    16: A(c("EARTH 2"), c("EARTH 104A"), c("EARTH 114")),
    17: c("CNCSP 250", g="B"),
    18: OR_(c("BL ST 1"), c("BL ST 5"), c("HIST 17A"), c("HIST 17B"), c("HIST 17C"), STAND),
    19: c("JAPAN 120A", g="C", eq=True),
    20: A(c("ART 12"), OR_(c("ART 1A"), c("ART 7C"), STAND, x("instructor approval"))),
    21: x("first-year IPQB graduate students only"),
    22: A(STAND, x("completion of 2 upper-division courses in Classics"), x("consent of instructor and department")),
    23: c("EEMB 146", g="C-"),
    24: A(x("2nd year Economics PhD student standing"), x("completion of Econometrics 2nd year PhD course sequence")),
    25: OR_(c("FR 6", eq=True), c("FR 6GS", eq=True)),
    26: A(OR_(c("MATH 2A"), c("MATH 3A"), c("MATH 34A"), c("ENV S 25")),
          OR_(A(c("CHEM 1A"), c("CHEM 1B")), A(c("ENV S 15A"), c("ENV S 15B")))),
    27: OR_(c("LING 101"), c("LING 108")),
    28: c("LAIS 10", cc=True),
    29: OR_(c("PORT 105A"), x("concurrent attendance")),
    30: OR_(c("MATH 115B", g="C"), CONSENT),
    31: c("LATIN 2", g="C"),
    32: OR_(c("PHIL 100B"), c("PHIL 100D"), c("PHIL 100E")),
    33: c("JAPAN 5", g="C", eq=True),
    34: A(c("ITAL 5"), OR_(c("ITAL 6", cc=True), STAND)),
    35: OR_(c("PER 57F"), x("instructor approval")),
    36: A(c("PSY 102"), OR_(c("PSY 106"), c("PSY 111")), MAJ),
    37: OR_(c("GEOL 104A"), c("GEOL 111"), CONSENT),
    38: A(c("FEMST 180"), c("FEMST 181"), MAJ),
    39: A(c("SHS 50"), c("SHS 166")),
    40: c("ARB 148B"),
    41: A(c("PHYS CS 15B"), CONSENT, MAJ),
    42: c("CH E 10"),
    43: OR_(A(c("ECE 162A"), c("ECE 162B"), c("ECE 162C")), A(c("MATRL 162A"), c("MATRL 162B"), c("ECE 162C")), c("ECE 144")),
    44: A(c("ENGL 24G", cc=True), CONSENT),
    45: A(c("WRIT 153A"), STAND, x("admitted to the Professional Writing Minor")),
    46: c("ENGR 195A"),
    47: A(c("GEOG 3B", eq=True), x("one or more upper division courses in atmospheric science, hydrology, ecology, or geological science")),
    48: c("SOC 1"),
    49: A(x("proficiency in JAVA programming"), c("ECE 152A", g="C-")),
    50: A(OR_(c("C LIT 50A", cc=True), c("C LIT 50B", cc=True), c("C LIT 50C", cc=True)), x("honors students only"), CONSENT),
    51: A(c("PSTAT 120A", g="C"), c("PSTAT 120B", g="C"), c("PSTAT 126", g="C")),
    52: A(x("enrollment by audition"), OR_(c("MUS A 136", cc=True), c("MUS A 137", cc=True), c("MUS A 137M", cc=True))),
    53: c("RG ST 65A"),
    54: c("HEB 3", eq=True),
    55: c("GER 2"),
    56: OR_(c("KOR 1"), c("KOR W 1")),
    57: OR_(c("HIST 9"), STAND),
    58: A(c("CMPSC 16", g="C"), c("MATH 4A", g="C")),
    59: A(c("MS 131"), x("junior standing")),
    60: OR_(c("CHIN 6", eq=True), c("CHIN 5NH", eq=True)),
    61: OR_(c("SPAN 5", g="C"), x("AP Spanish Language score of 5"), x("AP Spanish Language and Culture score of 5"),
            x("AP Spanish Literature score of 3"), x("AP Spanish Literature and Culture score of 4")),
    62: A(STAND, x("completion of 2 upper-division courses in Korean"), CONSENT),
    63: c("GREEK 101"),
    64: c("RUSS 5", cc=True, eq=True),
    65: OR_(A(STAND, x("completion of 2 upper-division courses in Education")), x("consent of department")),
    66: OR_(c("POL S 6"), c("GLOBL 2")),
    67: c("MCDB 133", g="C", cc=True),
    68: A(x("admission to the History of Art & Architecture Honors program"),
          x("completed at least 3 upper-division History of Art & Architecture courses"),
          x("completed at least one ARTHI seminar course"), x("overall minimum GPA of 3.0")),
    69: OR_(c("ED 221A"), x("permission of instructor")),
    70: A(c("MATH 4B"), c("PSTAT 172A")),
    71: A(x("concurrent enrollment in one of the French 154 series"), x("honors standing")),
    72: c("LATIN 1", g="C"),
    73: A(OR_(c("CHEM 1B"), c("CHEM 2B")), c("MATH 6B"), c("PHYS 3")),
    74: A(c("MATRL 207"), CONSENT),
    75: A(OR_(c("WRIT 2"), c("WRIT 2E")), STAND),
    76: A(STAND, x("completion of 2 upper-division courses in Feminist Studies")),
    77: c("MAT 276LA"),
    78: A(c("MS 142"), x("senior standing")),
    79: OR_(c("CMPSC 211C"), c("CH E 211C"), c("ECE 210C"), c("ME 210C")),
    80: c("PHIL 183"),
    81: A(c("MCDB 1A"), c("EEMB 2"), c("MCDB 1B"), c("EEMB 3", cc=True), OR_(c("MCDB 1BL", g="D-"), c("EEMB 2L", g="D-"))),
    82: c("PHYS 6B", g="C-"),
    83: c("JAPAN 120B", g="C", eq=True),
    84: A(OR_(c("SPAN 106", cc=True), c("LAIS 100", cc=True)), x("honors standing")),
    85: OR_(c("CHEM 142A"), c("CHEM W 142A")),
    86: OR_(A(c("WRIT 2"), c("WRIT 50")), x("Writing 109AA-ZZ"), c("ENGL 10")),
    87: OR_(A(OR_(c("GEOG 176A", eq=True), c("GEOG 12", eq=True), c("GEOG W 12", eq=True), c("ENV S 154", eq=True), c("EARTH 176", eq=True)),
              OR_(c("CMPSC 8", eq=True), c("GEOG 13", eq=True))), CONSENT),
    88: c("ENGR 195B"),
    89: A(c("BL ST 3", cc=True), CONSENT),
    90: A(c("ART 7D"), CONSENT),
    91: A(c("LING 222"), c("LING 234"), c("LING 235"), c("LING 256A")),
    92: A(c("CLASS 20A", cc=True), CONSENT),
    93: A(STAND, x("completion of 2 upper-division courses in Chicana/o Studies"), CONSENT),
    94: A(c("PHYS CS 34"), c("PHYS CS 35"), CONSENT, MAJ),
    95: A(x("enrollment by audition"), x("upper-division students")),
    96: A(c("ESM 201", cc=True), c("ESM 206", cc=True), c("ESM 263", cc=True)),
    97: OR_(c("SHS 121"), c("SHS 128")),
    98: A(c("GLOBL 2"), STAND),
    99: c("HEB 1", eq=True),
}

if __name__ == "__main__":
    todo = json.loads((ROOT / "data/heldout2_todo.json").read_text())
    assert len(todo) == 100 and set(L) == {t["id"] for t in todo}, "labels must cover every sampled id exactly once"
    items = [{"id": t["id"], "course_id": t["course_id"], "text": t["text"], "tree": L[t["id"]]} for t in todo]
    meta = {"label_source": "silver (LLM-written, not human)", "labeller": "LLM, from the text alone",
            "seed": 20261216, "n": len(items),
            "sampling": "scripts/sample_gold.py --n 100 --seed 20261216, round-robin over subjects, excluding all strings in "
                        "data/silver_prereqs.json and data/silver_prereqs_heldout.json",
            "written_before_parser_run": "written before the parser was run on these strings; labels never edited afterwards",
            "created_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    (ROOT / "data/silver_prereqs_heldout2.json").write_text(json.dumps({"metadata": meta, "items": items}, indent=1))
    print(f"wrote {len(items)} held-out-2 silver labels")
