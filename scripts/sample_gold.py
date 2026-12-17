"""Draw the strings you will hand-label for the gold set.

    python scripts/sample_gold.py            # writes data/gold_prereqs_todo.json (150 strings)

Sampling: distinct prerequisite strings that contain at least one digit, stratified by subject so
no single department dominates, fixed seed. Label each entry by filling `tree` using the format in
unitree/prereq/tree.py, then save the finished list as data/gold_prereqs.json.
We deliberately do NOT pre-fill `tree` from any parser: that would anchor your labels to its output
and inflate its score (add --draft only if you accept that bias)."""
import argparse
import json
import random
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from unitree.prereq.rules import RuleParser, clean_text  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--n", type=int, default=150)
ap.add_argument("--seed", type=int, default=7)
ap.add_argument("--out", default="data/gold_prereqs_todo.json")
ap.add_argument("--exclude", nargs="*", default=[], help="json files whose strings must not be drawn again (held-out sets)")
ap.add_argument("--draft", action="store_true", help="pre-fill tree with rule-parser output (biased!)")
a = ap.parse_args()

cat = pd.read_parquet(ROOT / "data/staged/catalog_courses.parquet")
cat = cat[cat.prereq_text.map(lambda t: any(ch.isdigit() for ch in clean_text(t)))].copy()
cat["text"] = cat.prereq_text.map(clean_text)
cat = cat.drop_duplicates("text")
seen = {t["text"] for f in a.exclude for t in json.loads((ROOT / f).read_text())}
cat = cat[~cat.text.isin(seen)]
rng = random.Random(a.seed)
by_subj = {s: g.to_dict("records") for s, g in cat.groupby("subject_code")}
for g in by_subj.values():
    rng.shuffle(g)
picked, subjects = [], sorted(by_subj)
while len(picked) < a.n and any(by_subj.values()):  # round-robin over subjects
    rng.shuffle(subjects)
    for s in subjects:
        if by_subj[s] and len(picked) < a.n:
            picked.append(by_subj[s].pop())
rp = RuleParser(pd.read_parquet(ROOT / "data/staged/catalog_subjects.parquet")) if a.draft else None
out = [{"id": i, "course_id": r["course_id"], "text": r["text"],
        "tree": rp.parse(r["text"]).tree if rp else None} for i, r in enumerate(picked)]
(ROOT / a.out).write_text(json.dumps(out, indent=1))
print(f"wrote {len(out)} strings from {len({r['course_id'].split()[0] for r in picked})} subjects")
