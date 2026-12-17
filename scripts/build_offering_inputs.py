"""Build the four parquet files that offering_scale.py and offering_multi_seed.py read, without a database.

usage: python scripts/build_offering_inputs.py offering-inputs

Downloads the public Daily Nexus courseGrades.csv (cached in data/raw) and applies the project's own ID rules. The
offering model reads the same arrays from these files as from the database when labels are grade records only.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from unitree import config as C  # noqa: E402
from unitree.etl.http import cached_file  # noqa: E402
from unitree.ids import normalize_padded, quarter_code, quarter_index, split_id  # noqa: E402


def main(out: Path) -> None:
    g = pd.read_csv(cached_file(C.RAW / "courseGrades.csv", f"{C.GRADES_BASE}/courseGrades.csv"))
    g["course_id"] = g["course"].map(normalize_padded)
    g["idx"] = [quarter_index(quarter_code(y, q)) for y, q in zip(g["year"], g["quarter"])]
    names = g["instructor"].astype(str).str.strip().str.upper()
    g["instructor_id"] = names.map({n: i for i, n in enumerate(sorted(set(names)), 1)})
    k = ["course_id", "idx"]
    ids = sorted(set(g.course_id))
    frames = dict(
        off=g[k].drop_duplicates().sort_values(k).assign(in_grades=True, in_api=False),
        enr=g.groupby(k, as_index=False)["nLetterStudents"].sum().rename(columns={"nLetterStudents": "n"}),
        ins=g[k + ["instructor_id"]].drop_duplicates().sort_values(k + ["instructor_id"]),
        crs=pd.DataFrame({"course_id": ids, "subject_code": [split_id(c)[0] for c in ids], "number": [split_id(c)[1] for c in ids]}))
    out.mkdir(parents=True, exist_ok=True)
    for name, df in frames.items():
        df.reset_index(drop=True).to_parquet(out / f"{name}.parquet")
        print(name, df.shape)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
