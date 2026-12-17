"""Score prerequisite parsers against a labelled set: the human gold set (data/gold_prereqs.json) when it exists,
otherwise the LLM-written silver set (data/silver_prereqs.json, scripts/silver_labels.py). The report says which.

Metrics:
  exact_match   normalized tree equals gold tree (OTHER leaves compared by type only; child order ignored)
  rel_P / rel_R AND/OR relation precision/recall: for every pair of course leaves, the operator at
                their lowest common ancestor, so an AND flattened to an OR is penalised.
  leaf_P / leaf_R  course-set precision/recall
  attr_acc      min_grade + concurrent agreement on courses found by both
"""
from __future__ import annotations

import json
import sys

import pandas as pd

from .. import config as C
from ..logutil import log
from .llm import HybridParser, LLMParser
from .rules import RuleParser
from .tree import attribute_matches, normalize, score_pair

GOLD = C.DATA / "gold_prereqs.json"
SILVER = {
    "silver development": C.DATA / "silver_prereqs.json",
    "silver held-out 1 (informed parser rules)": C.DATA / "silver_prereqs_heldout.json",
    "silver held-out 2 (informed parser rules)": C.DATA / "silver_prereqs_heldout2.json",
    "silver held-out 3 (never used for tuning)": C.DATA / "silver_prereqs_heldout3.json",
}


def _f1(p, r):
    return 2 * p * r / (p + r) if p + r else 0.0


def _bootstrap(per, B=2000, seed=0) -> dict:
    """Percentile 95% CIs over strings (resampling whole strings) for exact match, relation F1 and course-set F1."""
    import numpy as np
    a = np.array(per, dtype=float)
    rng = np.random.default_rng(seed)
    out: dict[str, list[float]] = {"exact_match_pct": [], "rel_f1": [], "leaf_f1": []}
    for _ in range(B):
        t = a[rng.integers(0, len(a), len(a))].sum(axis=0)
        out["exact_match_pct"].append(100 * t[0] / len(a))
        rp, rr = (t[1] / t[2] if t[2] else 0.0), (t[1] / t[3] if t[3] else 0.0)
        lp, lr = (t[4] / t[5] if t[5] else 0.0), (t[4] / t[6] if t[6] else 0.0)
        out["rel_f1"].append(_f1(rp, rr))
        out["leaf_f1"].append(_f1(lp, lr))
    return {k: [round(float(np.percentile(v, 2.5)), 3), round(float(np.percentile(v, 97.5)), 3)] for k, v in out.items()}


def load_labels(path) -> list[dict]:
    g = json.loads(path.read_text())
    if isinstance(g, dict):  # {"metadata": {...}, "items": [...]} (held-out 2 carries its provenance)
        g = g["items"]
    bad = [x["id"] for x in g if "text" not in x or "tree" not in x]
    assert not bad, f"label entries missing text/tree: {bad[:5]}"
    return g


def evaluate(parser, gold: list[dict], max_failures: int = 10) -> dict:
    agg = dict(rel_tp=0, rel_pred=0, rel_gold=0, leaf_tp=0, leaf_pred=0, leaf_gold=0)
    exact, fails, a_ok, a_tot = 0, [], 0, 0
    per = []  # per-string (exact, rel_tp, rel_pred, rel_gold, leaf_tp, leaf_pred, leaf_gold) for the bootstrap
    for g in gold:
        res = parser.parse(g["text"])
        pred, gt = res.tree, g["tree"]
        s = score_pair(pred, gt)
        for k in agg:
            agg[k] += s[k]
        ok, tot = attribute_matches(pred, gt)
        a_ok, a_tot = a_ok + ok, a_tot + tot
        is_exact = normalize(pred) == normalize(gt)
        per.append((int(is_exact), s["rel_tp"], s["rel_pred"], s["rel_gold"], s["leaf_tp"], s["leaf_pred"], s["leaf_gold"]))
        if is_exact:
            exact += 1
        elif len(fails) < max_failures:
            fails.append(dict(id=g["id"], course_id=g.get("course_id"), text=g["text"],
                              gold=normalize(gt, keep_text=True, sort=False),
                              pred=normalize(pred, keep_text=True, sort=False), flags=res.flags))
    n = len(gold)
    rp = agg["rel_tp"] / agg["rel_pred"] if agg["rel_pred"] else 0.0
    rr = agg["rel_tp"] / agg["rel_gold"] if agg["rel_gold"] else 0.0
    lp = agg["leaf_tp"] / agg["leaf_pred"] if agg["leaf_pred"] else 0.0
    lr = agg["leaf_tp"] / agg["leaf_gold"] if agg["leaf_gold"] else 0.0
    ci = _bootstrap(per)
    return dict(parser=parser.name, n=n, exact_match_pct=round(100 * exact / n, 1), ci95=ci,
                rel_precision=round(rp, 3), rel_recall=round(rr, 3), rel_f1=round(_f1(rp, rr), 3),
                leaf_precision=round(lp, 3), leaf_recall=round(lr, 3), leaf_f1=round(_f1(lp, lr), 3),
                attr_accuracy=round(a_ok / a_tot, 3) if a_tot else None, failures=fails)


def label_metadata(path) -> dict | None:
    g = json.loads(path.read_text())
    return g.get("metadata") if isinstance(g, dict) else None


def main() -> int:
    sets = {"human gold": GOLD} if GOLD.exists() else {k: v for k, v in SILVER.items() if v.exists()}
    if not sets:
        print(f"neither {GOLD} nor silver sets found (see scripts/sample_gold.py, scripts/silver_labels.py).")
        return 1
    subjects = pd.read_parquet(C.STAGED / "catalog_subjects.parquet")
    rules = RuleParser(subjects)
    results = []
    for name, path in sets.items():
        gold = load_labels(path)
        r = evaluate(rules, gold, max_failures=100)  # list every failure (no silent cap)
        r["label_source"] = "human gold" if name == "human gold" else "silver (labels written by an LLM, not a human)"
        r["split"] = name
        meta = label_metadata(path)
        if meta:
            r["label_metadata"] = meta
        results.append(r)
        if name == "human gold" and LLMParser.available():
            llm = LLMParser(subjects)
            hybrid = HybridParser(rules, llm)
            for rr in (evaluate(llm, gold), evaluate(hybrid, gold)):
                rr["label_source"], rr["split"] = r["label_source"], name
                results.append(rr)
            results[-1]["llm_calls"] = hybrid.llm_calls
            results[-1]["llm_model"] = llm.model
        elif name == "human gold":
            log.warning("no LLM configured (ANTHROPIC_API_KEY or LLM_BASE_URL): LLM/hybrid rows not computed")
    if "human gold" not in sets:
        log.warning("silver labels: LLM/hybrid parsers are NOT scored against LLM-written labels (circular)")
    (C.REPORTS / "prereq_eval.json").write_text(json.dumps(results, indent=1))
    for r in results:
        print({k: v for k, v in r.items() if k != "failures"})
    return 0


if __name__ == "__main__":
    sys.exit(main())
