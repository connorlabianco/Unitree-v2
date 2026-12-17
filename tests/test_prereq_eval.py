"""The metrics themselves are tested on tiny synthetic examples (NOT the gold set)."""
from unitree.prereq.evaluate import evaluate
from unitree.prereq.rules import ParseResult
from unitree.prereq.tree import course, pair_relations, score_pair, to_rows


def AND(*a): return {"op": "AND", "args": list(a)}
def OR(*a): return {"op": "OR", "args": list(a)}


def test_pair_relations_distinguish_and_from_or():
    assert pair_relations(AND(course("A 1"), course("B 2")))[frozenset(("A 1", "B 2"))] == "AND"
    assert pair_relations(OR(course("A 1"), course("B 2")))[frozenset(("A 1", "B 2"))] == "OR"


def test_v1_style_flattening_scores_poorly_on_relations():
    gold = AND(OR(course("A 1"), course("B 2")), OR(course("C 3"), course("D 4")))
    flat = OR(course("A 1"), course("B 2"), course("C 3"), course("D 4"))  # ANDs flattened to ORs
    s = score_pair(flat, gold)
    assert s["leaf_tp"] == 4  # right courses ...
    assert s["rel_tp"] < s["rel_gold"]  # ... wrong logic is penalised


class Fixed:
    name = "fixed"
    def __init__(self, tree): self.tree = tree
    def parse(self, text): return ParseResult(self.tree, [], text)


def test_evaluate_exact_match_and_failures():
    gold = [dict(id=0, course_id="X 1", text="t", tree=AND(course("A 1"), course("B 2")))]
    ok = evaluate(Fixed(AND(course("B 2"), course("A 1"))), gold)
    assert ok["exact_match_pct"] == 100.0 and ok["rel_f1"] == 1.0 and not ok["failures"]
    bad = evaluate(Fixed(OR(course("A 1"), course("B 2"))), gold)
    assert bad["exact_match_pct"] == 0.0 and bad["rel_precision"] == 0.0 and len(bad["failures"]) == 1


def test_to_rows_tree_shape():
    nodes, edges, nxt = to_rows("X 1", AND(course("A 1"), OR(course("B 2"), course("C 3"))), 1)
    assert [n["node_type"] for n in nodes] == ["AND", "COURSE", "OR", "COURSE", "COURSE"]
    assert len(edges) == 4 and nxt == 6 and sum(n["is_root"] for n in nodes) == 1


def test_heldout3_is_disjoint_and_documented():
    """The untouched set must not overlap earlier sets and must carry its protocol metadata."""
    import json

    from unitree import config as C
    h3 = json.loads((C.DATA / "silver_prereqs_heldout3.json").read_text())
    assert h3["metadata"]["seed"] == 20261217 and len(h3["items"]) == 100
    assert len(h3["metadata"]["rules_py_sha256"]) == 64
    assert "written before the parser was run" in h3["metadata"]["written_before_parser_run"]
    texts = {t["text"] for t in h3["items"]}
    for f in ("silver_prereqs.json", "silver_prereqs_heldout.json", "silver_prereqs_heldout2.json"):
        d = json.loads((C.DATA / f).read_text())
        d = d["items"] if isinstance(d, dict) else d
        assert not texts & {t["text"] for t in d}, f
