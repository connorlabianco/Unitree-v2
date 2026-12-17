"""Data-quality gate used by CI. Exits non-zero on any failure."""
import json
import sys
from pathlib import Path

from sqlalchemy import create_engine, text

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from unitree import config as C  # noqa: E402

# Conservative floors, below what the public sources currently yield; they catch a broken download, not drift.
MIN_ROWS = {"courses": 10000, "grade_distributions": 90000, "course_offerings": 60000, "prereq_raw": 5000,
            "majors": 100, "instructors": 4000}

bad = []
with create_engine(C.DATABASE_URL).connect() as cx:
    for view in ("dq_null_course_ids", "dq_orphan_prereq_edges"):
        n = cx.execute(text(f"select count(*) from {view}")).scalar()
        print(f"{view}: {n}")
        if n:
            bad.append(f"{view} has {n} rows")
    for t, floor in MIN_ROWS.items():
        n = cx.execute(text(f"select count(*) from {t}")).scalar()
        print(f"{t}: {n} (min {floor})")
        if n < floor:
            bad.append(f"{t} has {n} < {floor} rows")
    # GPA forecasts: in range, no nulls, interval brackets the point forecast
    n_bad = cx.execute(text("""select count(*) from gpa_forecasts where expected_gpa is null or expected_gpa < 0 or expected_gpa > 4
                               or lo80 > expected_gpa or hi80 < expected_gpa or lo90 > lo80 or hi90 < hi80""")).scalar()
    n_fc = cx.execute(text("select count(*) from gpa_forecasts")).scalar()
    print(f"gpa_forecasts: {n_fc} rows, {n_bad} malformed")
    if n_fc < 3000 or n_bad:
        bad.append(f"gpa_forecasts: {n_fc} rows, {n_bad} malformed")
pr = json.loads((C.REPORTS / "pipeline.json").read_text()).get("prereq_parse", {})
print("mandatory prerequisite cycles:", pr.get("mandatory_cycles"))
if pr.get("mandatory_cycles") != 0:
    bad.append(f"mandatory prerequisite cycles: {pr.get('mandatory_cycles')}")
if bad:
    print("FAILED:\n- " + "\n- ".join(bad))
    sys.exit(1)
print("data quality OK")
