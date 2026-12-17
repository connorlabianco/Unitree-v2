"""Daily Nexus grades (dailynexusdata/grades-data). Downloaded, never hand-edited."""
from __future__ import annotations

import pandas as pd

from .. import config as C
from ..ids import normalize_padded, quarter_code
from ..logutil import record, stage
from .http import cached_file


def stage_grades() -> pd.DataFrame:
    with stage("grades_stage"):
        gp = cached_file(C.RAW / "courseGrades.csv", f"{C.GRADES_BASE}/courseGrades.csv")
        cached_file(C.RAW / "ges_long_form.csv", f"{C.GRADES_BASE}/ges_long_form.csv")
        g = pd.read_csv(gp)
        record("grades_stage", raw_rows=len(g))
        g["course_id"] = g["course"].map(normalize_padded)
        g["quarter_code"] = [quarter_code(y, q) for y, q in zip(g["year"], g["quarter"])]
        g["instructor"] = g["instructor"].astype(str).str.strip().str.upper()
        g = g.rename(columns={"nLetterStudents": "n_letter", "nPNPStudents": "n_pnp", "avgGPA": "avg_gpa"})
        g.columns = [c.lower() if c not in ("A", "B", "C", "D", "F") else c.lower() for c in g.columns]
        keep = ["course_id", "instructor", "quarter_code", "a", "b", "c", "d", "f", "ap", "am", "bp",
                "bm", "cp", "cm", "dp", "dm", "n_letter", "n_pnp", "avg_gpa"]
        out = g[keep]
        # a (course, instructor, quarter) can appear on several rows (e.g. several sections): sum counts
        cnt = [c for c in keep if c not in ("course_id", "instructor", "quarter_code", "avg_gpa")]
        grp = out.groupby(["course_id", "instructor", "quarter_code"], as_index=False)
        agg = grp[cnt].sum()
        w = out.assign(w=out["avg_gpa"] * out["n_letter"]).groupby(
            ["course_id", "instructor", "quarter_code"])["w"].sum().values
        agg["avg_gpa"] = (w / agg["n_letter"].where(agg["n_letter"] > 0)).round(4)
        record("grades_stage", rows_after_merge=len(agg),
               merged_duplicate_rows=len(g) - len(agg))
        agg.to_parquet(C.STAGED / "grades.parquet")
        return agg


if __name__ == "__main__":
    stage_grades()
