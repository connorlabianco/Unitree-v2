"""Label-free consistency check of the rule parser over EVERY prerequisite string (no gold set needed).

An independent regex pulls the course-number-looking tokens out of the raw text ('130A', '107A-B-C' -> 107A 107B 107C);
we then compare them with the course numbers in the parsed tree.

  recall     share of text numbers that appear as a course number in the tree (a miss = a dropped course)
  precision  share of tree course numbers that appear in the text (a miss = an invented course)
  clean      share of strings where both are perfect

It checks WHICH courses were found, not subjects, AND/OR structure or attributes (see evaluate.py for those), and its
extractor is a heuristic: quantities ('2 upper-division courses', '3.0 units'), test scores and ranges are excluded.
Run: python -m unitree.prereq.auto_eval
"""
from __future__ import annotations

import json
import re

import pandas as pd
from sqlalchemy import create_engine, text

from .. import config as C
from ..ids import split_id
from ..logutil import log
from .rules import RuleParser, clean_text
from .tree import course_ids

TOK = re.compile(r"(?<![\w.>=-])(\d{1,3})([A-Za-z]{0,3})((?:-[A-Za-z]{1,3})*)(?![\w.]*\d)(?![\w])")
LAB = re.compile(r"(?<![\w.])(\d{1,3})([A-Za-z]{0,2})-(?:\1)?([A-Za-z]{1,3})(?![\w-])")
QTY_AFTER = re.compile(r"^\s*(?:units?|upper|lower|prior|courses?|quarters?|years?|hours?|%|percent|students?|credits?|semesters?|or\s+more|"
                       r"week|weeks|minutes?|to\s+\d|-\d)", re.I)
BEFORE_SKIP = re.compile(r"(?:\bAP|\bIB|\bWAIV|score\s+of|GPA|point\s+average|at\s+least|minimum\s+of|more\s+than|less\s+than|"
                         r"no\s+more\s+than|one|two|three|four|five|six|completion\s+of|complete|completed|first|second|third|"
                         r"year|level|grade|passing|[>=]=?)\s*$", re.I)


def text_numbers(raw: str) -> set[str]:
    t = re.sub(r"\(\d\)", " ", clean_text(raw))  # '(1) ... (2) ...' list markers
    out: set[str] = set()
    for m in LAB.finditer(t):  # lab pairs 1B-BL, 2-2L -> 1B 1BL / 2 2L (series like 104A-B-C go through TOK)
        d, l, part = m.groups()
        if not l or part.upper().startswith(l.upper()) or len(part) > 1 and not l:
            out.update({(d + l).upper(), (d + part).upper()} if l or len(part) <= 3 else set())
    t = LAB.sub(lambda m: " " * len(m.group(0)) if (not m.group(2) or m.group(3).upper().startswith(m.group(2).upper())) and len(m.group(3)) > (0 if not m.group(2) else len(m.group(2))) else m.group(0), t)
    for m in TOK.finditer(t):
        digits, letters, rest = m.groups()
        if QTY_AFTER.match(t[m.end():]) or BEFORE_SKIP.search(t[:m.start()]):
            continue
        if re.match(r"^[A-Za-z]*$", letters) and len(digits) == 3 and not letters and 1900 <= int(digits) <= 2100:
            continue
        parts = [x for x in rest.split("-") if x]
        if parts:
            if len(letters) == 2 and letters[1].upper() == "A" and letters[0].upper() != "A" and all(len(x) == 1 for x in parts):
                out.update([(digits + letters).upper()] + [(digits + letters[0] + x).upper() for x in parts])  # 209LA-B-C
            elif len(letters) == 2 and all(len(x) == 2 and x[0].upper() == letters[0].upper() for x in parts):
                out.update(digits + l.upper() for l in [letters] + parts)  # 276LA-LB-LC
            elif len(letters) > 1 or len(parts) == 1 and len(parts[0]) > 1 or any(len(x) > 2 for x in parts):
                continue  # '109AA-ZZ' is a range, not enumerable
            else:
                out.update(digits + l.upper() for l in [letters] + parts)  # 104A-B-C, 6A-AL-B-BL
        else:
            out.add((digits + letters).upper())
    return out


def tree_numbers(tree) -> set[str]:
    return {split_id(c)[1].upper() for c in course_ids(tree)}


def run() -> dict:
    eng = create_engine(C.DATABASE_URL)
    with eng.connect() as cx:
        rows = [(r[0], r[1]) for r in cx.execute(text("SELECT course_id, text FROM prereq_raw"))]
    rp = RuleParser(pd.read_parquet(C.STAGED / "catalog_subjects.parquet"))
    tp = pred = gold = clean = n = 0
    misses = []
    for cid, raw in rows:
        want = text_numbers(raw)
        if not want and not re.search(r"\d", raw):
            continue
        got = tree_numbers(rp.parse(raw).tree)
        n += 1
        hit = want & got
        tp, pred, gold = tp + len(hit), pred + len(got), gold + len(want)
        if want == got:
            clean += 1
        elif len(misses) < 25:
            misses.append(dict(course_id=cid, text=clean_text(raw)[:200], in_text_only=sorted(want - got), in_tree_only=sorted(got - want)))
    res = dict(n_strings=n, number_recall=round(tp / gold, 4) if gold else None, number_precision=round(tp / pred, 4) if pred else None,
               clean_strings_pct=round(100 * clean / n, 1) if n else None, examples=misses)
    (C.REPORTS / "prereq_auto_eval.json").write_text(json.dumps(res, indent=1))
    log.info("auto eval: %s", {k: v for k, v in res.items() if k != "examples"})
    return res


if __name__ == "__main__":
    r = run()
    print({k: v for k, v in r.items() if k != "examples"})
    for e in r["examples"][:12]:
        print(e)
