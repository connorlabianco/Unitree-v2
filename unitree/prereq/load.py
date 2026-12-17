"""Parse every prereq_raw row and store the AND/OR trees as prereq_nodes / prereq_edges."""
from __future__ import annotations

import os

import pandas as pd
from sqlalchemy import create_engine, text

from .. import config as C
from ..etl.load import copy_df
from ..logutil import log, record, stage
from .llm import HybridParser, LLMParser
from .rules import RuleParser
from .tree import mandatory_refs, to_rows


def find_cycles(edges: list[tuple[str, str]]) -> list[list[str]]:
    """Cycles in the course-level prerequisite graph (dependent -> required). Iterative DFS."""
    g: dict[str, list[str]] = {}
    for a, b in edges:
        g.setdefault(a, []).append(b)
    color: dict[str, int] = {}
    cycles: list[list[str]] = []
    for s in list(g):
        if color.get(s):
            continue
        stack = [(s, iter(g.get(s, [])))]
        path = [s]
        color[s] = 1
        while stack:
            node, it = stack[-1]
            nxt = next(it, None)
            if nxt is None:
                color[node] = 2
                stack.pop()
                path.pop()
            elif color.get(nxt) == 1:
                cycles.append(path[path.index(nxt):] + [nxt])
            elif not color.get(nxt):
                color[nxt] = 1
                stack.append((nxt, iter(g.get(nxt, []))))
                path.append(nxt)
    return cycles


def get_parser(subjects: pd.DataFrame):
    rules = RuleParser(subjects)
    if os.environ.get("PREREQ_PARSER", "auto") != "rules" and LLMParser.available():
        return HybridParser(rules, LLMParser(subjects))
    return rules


def load_prereqs() -> None:
    eng = create_engine(C.DATABASE_URL)
    subjects = pd.read_parquet(C.STAGED / "catalog_subjects.parquet")
    with eng.connect() as cx:
        raw = pd.read_sql(text("select course_id, text from prereq_raw"), cx)
        known = set(pd.read_sql(text("select course_id from courses"), cx).course_id)
    parser = get_parser(subjects)
    with stage("prereq_parse"):
        nodes, edges, nid, n_tree, n_empty = [], [], 1, 0, 0
        mand: set[tuple[str, str]] = set()
        flagged = 0
        for r in raw.itertuples():
            res = parser.parse(r.text)
            flagged += bool(res.flags)
            if res.tree is None:
                n_empty += 1
                continue
            mand |= {(r.course_id, c) for c in mandatory_refs(res.tree) if c != r.course_id}
            n, e, nid = to_rows(r.course_id, res.tree, nid)
            nodes += n
            edges += e
            n_tree += 1
        nd, ed = pd.DataFrame(nodes), pd.DataFrame(edges)
        # references to courses that are not in `courses` (retired/typo): keep node, null the FK-ish ref
        # is not needed (ref_course_id has no FK); they are reported by dq_prereq_unknown_course_refs.
        with eng.begin() as cx:
            cx.execute(text("TRUNCATE prereq_edges, prereq_nodes CASCADE"))
            copy_df(cx, "prereq_nodes", nd[["node_id", "course_id", "node_type", "ref_course_id", "min_grade",
                                           "concurrent_ok", "or_equivalent", "text", "is_root"]])
            copy_df(cx, "prereq_edges", ed[["parent_id", "child_id", "ord"]])
            cx.execute(text((C.SQL_DIR / "views.sql").read_text()))
        crs = nd[nd.node_type == "COURSE"]
        # Invariant: the MANDATORY prerequisite graph (AND-reachable, non-concurrent) is acyclic.
        # Corequisite pairs and OR-alternative loops are reported separately, not errors.
        allp = sorted({(r.course_id, r.ref_course_id) for r in crs.itertuples() if r.ref_course_id != r.course_id})
        cycles = find_cycles(sorted(mand))
        cycles_incl_co = find_cycles(allp)
        refs = nd[nd.node_type == "COURSE"].ref_course_id
        record("prereq_parse", parser=parser.name, strings=len(raw), trees=n_tree, empty_after_parse=n_empty,
               flagged_uncertain=int(flagged), nodes=len(nd), edges=len(ed), course_refs=int(len(refs)),
               course_refs_in_courses_table=int(refs.isin(known).sum()), mandatory_cycles=len(cycles),
               example_cycles=[" -> ".join(c) for c in cycles[:5]],
               cycles_incl_alternatives_and_corequisites=len(cycles_incl_co))
        log.info("prereqs: %d trees, %d nodes, %d mandatory-prereq cycles (%d incl. OR-alternatives/corequisites)", n_tree, len(nd), len(cycles), len(cycles_incl_co))


if __name__ == "__main__":
    load_prereqs()
