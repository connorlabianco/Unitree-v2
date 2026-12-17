"""Inter-annotator agreement on held-out set 3, and the parser scored against both label sets.

Annotator A: the silver labels (data/silver_prereqs_heldout3.json). Annotator B: a blind relabel by a different LLM
(data/silver_prereqs_heldout3_b.json), made from the strings and the written conventions only. Writes reports/annotator_agreement.json.

    python scripts/annotator_agreement.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from unitree import config as C  # noqa: E402
from unitree.prereq.evaluate import evaluate, load_labels  # noqa: E402
from unitree.prereq.rules import RuleParser  # noqa: E402
from unitree.prereq.tree import normalize  # noqa: E402


class LabelSet:
    """Presents one annotator's labels through the parser interface so evaluate() can score annotator vs annotator."""

    def __init__(self, items, name):
        self.name, self._t = name, {x["text"]: x["tree"] for x in items}

    def parse(self, text):
        return SimpleNamespace(tree=self._t[text], flags=[])


def main() -> dict:
    A = load_labels(ROOT / "data/silver_prereqs_heldout3.json")
    B = load_labels(ROOT / "data/silver_prereqs_heldout3_b.json")
    assert [x["id"] for x in A] == [x["id"] for x in B]
    assert all(a["text"] == b["text"] for a, b in zip(A, B))
    agree = [normalize(a["tree"]) == normalize(b["tree"]) for a, b in zip(A, B)]
    rng = np.random.default_rng(0)
    boots = [float(np.mean(rng.choice(agree, len(agree)))) * 100 for _ in range(2000)]
    ab = evaluate(LabelSet(B, "annotator B"), A, max_failures=100)
    subjects = pd.read_parquet(C.STAGED / "catalog_subjects.parquet")
    rules = RuleParser(subjects)
    vs_a, vs_b = evaluate(rules, A, max_failures=100), evaluate(rules, B, max_failures=100)
    both = [i for i, (a, b) in enumerate(zip(A, B)) if normalize(a["tree"]) == normalize(b["tree"])]
    sub = [A[i] for i in both]
    vs_consensus = evaluate(rules, sub, max_failures=100) if sub else None
    keep = ("n", "exact_match_pct", "ci95", "rel_f1", "leaf_f1", "attr_accuracy")
    out = dict(
        note="Both label sets are LLM-written (different models, second one blind to the first); neither is human-verified.",
        annotator_exact_agreement_pct=round(100 * float(np.mean(agree)), 1),
        annotator_exact_agreement_ci95=[round(float(np.percentile(boots, 2.5)), 1), round(float(np.percentile(boots, 97.5)), 1)],
        annotator_leaf_f1=ab["leaf_f1"], annotator_relation_f1=ab["rel_f1"], annotator_attr_accuracy=ab["attr_accuracy"],
        parser_vs_annotator_A={k: vs_a[k] for k in keep}, parser_vs_annotator_B={k: vs_b[k] for k in keep},
        parser_vs_consensus_subset=({k: vs_consensus[k] for k in keep} if vs_consensus else None),
        n_strings_where_annotators_agree=len(both),
        disagreements=[dict(id=a["id"], text=a["text"], A=normalize(a["tree"], keep_text=True, sort=False),
                            B=normalize(b["tree"], keep_text=True, sort=False)) for a, b, ok in zip(A, B, agree) if not ok],
    )
    (C.REPORTS / "annotator_agreement.json").write_text(json.dumps(out, indent=1))
    print({k: v for k, v in out.items() if k != "disagreements"})
    return out


if __name__ == "__main__":
    main()
