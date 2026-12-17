"""Rebuild planner `Data` as it would have looked at a past cutoff quarter (in memory, no database access).

What is as-of: the same-quarter history (hist), which catalog courses are "new" (no graded offering up to the cutoff),
the offering probabilities (only for target quarters AFTER the cutoff), the published schedule (only if given), and the
grade-offering grid used by the 'analog' scheme (columns up to the cutoff only).
What is NOT as-of (stated limitation): the catalog, the prerequisite trees, the major requirements and the unit values
are today's. A backtest therefore applies today's catalog to the past.
History comes from GRADED offerings only (the Panel must have been built with label_source='grades')."""
from __future__ import annotations

from dataclasses import replace

import numpy as np

from ..ids import index_to_code, quarter_index
from .plan import Data

HIST_OCC = 3   # same quarter-of-year occurrences used by the history rule (fixed denominator 3, as in load_data)


def hist_asof(panel, cutoff_idx: int) -> dict[tuple[str, int], float]:
    """(course, quarter-of-year) -> share of the last 3 same-quarter occurrences (idx <= cutoff) in which it ran."""
    out: dict[tuple[str, int], float] = {}
    last_col = min(panel.col(cutoff_idx), panel.O.shape[1] - 1)
    for q in (1, 2, 3, 4):
        cols = [j for j in range(last_col, -1, -1) if (panel.idx0 + j) % 4 + 1 == q][:HIST_OCC]
        if not cols:
            continue
        cnt = panel.O[:, cols].sum(1)
        for i in np.nonzero(cnt)[0]:
            out[(panel.courses[i], q)] = float(cnt[i]) / HIST_OCC
    return out


def build_data_asof(base: Data, panel, probs: dict, cutoff_idx: int, published: set | None = None) -> Data:
    """`probs`: (course, quarter code) -> P(offered), for target quarters after the cutoff (earlier keys are dropped).
    `published`: courses on the schedule published for quarter cutoff+1, or None when nothing was published yet."""
    last_col = min(panel.col(cutoff_idx), panel.O.shape[1] - 1)
    seen = panel.O[:, : last_col + 1].any(1)
    seen_courses = {panel.courses[i] for i in np.nonzero(seen)[0]}
    new_courses = {c for c in base.catalog if c not in seen_courses}
    pr = {k: float(v) for k, v in probs.items() if quarter_index(k[1]) > cutoff_idx}
    analog = dict(O=panel.O[:, : last_col + 1].copy(), courses=list(panel.courses), idx0=int(panel.idx0),
                  cutoff=int(cutoff_idx))
    return replace(
        base, pred={}, prob=pr, pred_quarters={k[1] for k in pr}, hist=hist_asof(panel, cutoff_idx),
        new_courses=new_courses,
        published_quarter=index_to_code(cutoff_idx + 1) if published is not None else None,
        published=set(published) if published is not None else set(), analog=analog)
