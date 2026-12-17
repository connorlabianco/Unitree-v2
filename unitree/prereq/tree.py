"""Prerequisite trees: representation, normalization, and the metrics used to score parsers.

Tree JSON (this is also the gold-set format):
  {"op": "AND"|"OR", "args": [node, ...]}
  {"course": "CMPSC 40", "min_grade": "C"|null, "concurrent": bool, "or_equivalent": bool}
  {"other": "consent of instructor"}      # any non-course condition (standing, consent, major...)
An empty prerequisite is `null`.
"""
from __future__ import annotations

import itertools
import json
from typing import Any

Node = dict[str, Any]


def course(cid: str, min_grade=None, concurrent=False, or_equivalent=False) -> Node:
    return {"course": cid, "min_grade": min_grade, "concurrent": bool(concurrent),
            "or_equivalent": bool(or_equivalent)}


def clean_text(text: str) -> str:
    """Display text for an 'other' condition: the parser's internal 'and' placeholder must never reach a user."""
    return text.replace(" ∧ ", " and ").replace("∧", " and ").strip()


def other(text: str) -> Node:
    return {"other": clean_text(text)}


def _key(n: Node) -> str:
    return json.dumps(n, sort_keys=True)


def normalize(n: Node | None, keep_text: bool = False, sort: bool = True) -> Node | None:
    """Canonical form: flatten same-op nesting, drop duplicate children, sort children, collapse
    single-child groups. OTHER leaves are compared by type only (text is free-form)."""
    if n is None:
        return None
    if "op" not in n:
        if "other" in n:
            return {"other": n["other"] if keep_text else ""}
        return {"course": n["course"], "min_grade": n.get("min_grade"),
                "concurrent": bool(n.get("concurrent")), "or_equivalent": bool(n.get("or_equivalent"))}
    kids: list[Node] = []
    for a in n["args"]:
        a = normalize(a, keep_text, sort)
        if a is None:
            continue
        if a.get("op") == n["op"]:
            kids.extend(a["args"])
        else:
            kids.append(a)
    uniq = {_key(k): k for k in kids}  # insertion order preserved
    kids = [uniq[k] for k in (sorted(uniq) if sort else uniq)]
    if not kids:
        return None
    return kids[0] if len(kids) == 1 else {"op": n["op"], "args": kids}


def make_group(op: str, args: list[Node]) -> Node | None:
    args = [a for a in args if a is not None]
    if not args:
        return None
    return args[0] if len(args) == 1 else {"op": op, "args": args}


def leaves(n: Node | None) -> list[Node]:
    if n is None:
        return []
    if "op" in n:
        return [l for a in n["args"] for l in leaves(a)]
    return [n]


def course_ids(n: Node | None) -> set[str]:
    return {l["course"] for l in leaves(n) if "course" in l}


def pair_relations(n: Node | None) -> dict[frozenset, str]:
    """For every pair of course leaves: the operator at their lowest common ancestor.
    This is the 'AND/OR edge' used for precision/recall."""
    rel: dict[frozenset, str] = {}

    def walk(x: Node) -> list[str]:
        if "op" not in x:
            return [x["course"]] if "course" in x else []
        groups = [walk(a) for a in x["args"]]
        for g1, g2 in itertools.combinations(groups, 2):
            for a, b in itertools.product(g1, g2):
                if a != b:
                    rel.setdefault(frozenset((a, b)), x["op"])
        return [c for g in groups for c in g]

    if n:
        walk(normalize(n) or {})
    return rel


def score_pair(pred: Node | None, gold: Node | None) -> dict:
    """Single-example AND/OR relation counts + course-set counts."""
    rp, rg = pair_relations(pred), pair_relations(gold)
    tp = sum(1 for k, v in rp.items() if rg.get(k) == v)
    cp, cg = course_ids(pred), course_ids(gold)
    return dict(rel_tp=tp, rel_pred=len(rp), rel_gold=len(rg),
                leaf_tp=len(cp & cg), leaf_pred=len(cp), leaf_gold=len(cg))


def attribute_matches(pred: Node | None, gold: Node | None) -> tuple[int, int]:
    """min_grade / concurrent agreement over course leaves present in both."""
    pl = {l["course"]: l for l in leaves(pred) if "course" in l}
    gl = {l["course"]: l for l in leaves(gold) if "course" in l}
    ok = tot = 0
    for c in pl.keys() & gl.keys():
        for f in ("min_grade", "concurrent"):
            tot += 1
            ok += (pl[c].get(f) or None) == (gl[c].get(f) or None) or (f == "concurrent" and bool(pl[c].get(f)) == bool(gl[c].get(f)))
    return ok, tot


def to_rows(course_id: str, tree: Node | None, next_id: int) -> tuple[list[dict], list[dict], int]:
    """Flatten a tree into prereq_nodes / prereq_edges rows."""
    nodes: list[dict] = []
    edges: list[dict] = []
    if tree is None:
        return nodes, edges, next_id

    def rec(n: Node, parent: int | None, ord_: int, root: bool) -> None:
        nonlocal next_id
        nid = next_id
        next_id += 1
        if "op" in n:
            nodes.append(dict(node_id=nid, course_id=course_id, node_type=n["op"], ref_course_id=None,
                              min_grade=None, concurrent_ok=False, or_equivalent=False, text=None,
                              is_root=root))
        elif "course" in n:
            nodes.append(dict(node_id=nid, course_id=course_id, node_type="COURSE",
                              ref_course_id=n["course"], min_grade=n.get("min_grade"),
                              concurrent_ok=bool(n.get("concurrent")),
                              or_equivalent=bool(n.get("or_equivalent")), text=None, is_root=root))
        else:
            nodes.append(dict(node_id=nid, course_id=course_id, node_type="OTHER", ref_course_id=None,
                              min_grade=None, concurrent_ok=False, or_equivalent=False,
                              text=n.get("other"), is_root=root))
        if parent is not None:
            edges.append(dict(parent_id=parent, child_id=nid, ord=ord_))
        for i, a in enumerate(n.get("args", [])):
            rec(a, nid, i, False)

    rec(tree, None, 0, True)
    return nodes, edges, next_id


def satisfied(n: Node | None, have: set[str], taking: set[str] = frozenset(),
              other_ok: bool = True) -> bool:
    """Is the prerequisite tree satisfied? `taking` = courses in the same quarter (concurrent_ok)."""
    if n is None:
        return True
    if "op" in n:
        if n["op"] == "AND":
            return all(satisfied(a, have, taking, other_ok) for a in n["args"])
        # An OR that offers real courses is satisfied through those courses: a free-text condition (consent, a grade
        # remark the parser split off, an exam score) must not stand in for them when we plan or validate.
        real = [a for a in n["args"] if course_ids(a)]
        return any(satisfied(a, have, taking, other_ok) for a in (real or n["args"]))
    if "course" in n:
        return n["course"] in have or (n.get("concurrent") and n["course"] in taking)
    return other_ok


def mandatory_refs(n: Node | None) -> set[str]:
    """Courses that MUST be completed earlier: reachable from the root through AND nodes only,
    and not allowed concurrently. A cycle among these makes a course impossible to take; cycles
    through OR-alternatives (course X lists Y as one option and vice versa) are harmless."""
    if n is None:
        return set()
    if "op" in n:
        return set().union(*(mandatory_refs(a) for a in n["args"])) if n["op"] == "AND" else set()
    return {n["course"]} if "course" in n and not n.get("concurrent") else set()
