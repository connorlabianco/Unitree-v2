"""staged -> clean: build Postgres from staged parquet files. Idempotent: the schema is dropped and
rebuilt in one transaction, so reruns give the same database."""
from __future__ import annotations

import pandas as pd
import io

from sqlalchemy import create_engine, text

from .. import config as C
from ..ids import index_to_code, level_band, quarter_index, split_id, QNAME
from ..logutil import log, record, stage


def copy_df(cx, table: str, df: pd.DataFrame) -> None:
    """Bulk-load a DataFrame with COPY (fast, and errors are one line, not a 2MB SQL dump)."""
    if df.empty:
        return
    cols = list(df.columns)
    df = df.copy()
    for c in cols:  # whole-number float columns (ints that gained NaN in a merge) must be written without ".0"
        if pd.api.types.is_float_dtype(df[c]) and (df[c].dropna() % 1 == 0).all():
            df[c] = df[c].astype("Int64")
    buf = io.StringIO()
    df.astype(object).where(df.notna(), None).to_csv(buf, index=False, header=False, na_rep="\\N")
    buf.seek(0)
    raw = cx.connection.driver_connection
    with raw.cursor() as cur:
        with cur.copy(f"COPY {table} ({', '.join(cols)}) FROM STDIN WITH (FORMAT csv, NULL '\\N')") as cp:
            while chunk := buf.read(1 << 20):
                cp.write(chunk)


def _quarters(codes: set[str]) -> pd.DataFrame:
    lo, hi = min(map(quarter_index, codes)), max(map(quarter_index, codes))
    rows = []
    for i in range(lo, hi + 1):
        c = index_to_code(i)
        rows.append(dict(quarter_code=c, year=int(c[:4]), q=int(c[4]), name=QNAME[int(c[4])], idx=i))
    return pd.DataFrame(rows)


def load_all() -> None:
    eng = create_engine(C.DATABASE_URL)
    cat = pd.read_parquet(C.STAGED / "catalog_courses.parquet")
    subj = pd.read_parquet(C.STAGED / "catalog_subjects.parquet")
    gr = pd.read_parquet(C.STAGED / "grades.parquet")
    api_p = C.STAGED / "api_sections.parquet"
    api = pd.read_parquet(api_p) if api_p.exists() else pd.DataFrame()

    with stage("load_clean"):
        # courses: catalog + courses seen only in grades/API (flagged in_catalog=False)
        known = set(cat.course_id)
        extra_ids = (set(gr.course_id) | set(api.get("course_id", []))) - known
        extra = pd.DataFrame({"course_id": sorted(extra_ids)})
        if len(extra):
            sn = extra.course_id.map(split_id)
            extra["subject_code"] = [s for s, _ in sn]
            extra["number"] = [n for _, n in sn]
            extra["level_band"] = extra["number"].map(level_band)
        extra["in_catalog"] = False
        cat = cat.assign(in_catalog=True)
        courses = pd.concat([cat.drop(columns="prereq_text"), extra], ignore_index=True)
        subjects = pd.concat([subj, pd.DataFrame({"subject_code": sorted(set(courses.subject_code) - set(subj.subject_code)),
                                                  "name": None})], ignore_index=True)
        quarters = _quarters(set(gr.quarter_code) | set(api.get("quarter_code", [])))
        names = sorted(set(gr.instructor) | set(api.get("instructor", pd.Series(dtype=str)).dropna()))
        inst = pd.DataFrame({"name_key": names}); inst["instructor_id"] = range(1, len(inst) + 1)
        imap = dict(zip(inst.name_key, inst.instructor_id))

        gd = gr.assign(instructor_id=gr.instructor.map(imap)).drop(columns="instructor")
        off = gd[["course_id", "quarter_code"]].drop_duplicates().assign(in_grades=True)
        if len(api):
            ag = api.groupby(["course_id", "quarter_code"]).agg(
                n_sections=("enroll_code", "count"), enrolled=("enrolled", "sum"),
                capacity=("capacity", "sum")).reset_index().assign(in_api=True)
            off = off.merge(ag, how="outer", on=["course_id", "quarter_code"])
        for col, default in (("in_grades", False), ("in_api", False)):
            if col not in off: off[col] = default
            off[col] = off[col].fillna(False).astype(bool)

        with eng.begin() as cx:
            cx.execute(text((C.SQL_DIR / "schema.sql").read_text()))
            copy_df(cx, "subjects", subjects)
            copy_df(cx, "courses", courses)
            inst[["instructor_id", "name_key"]].to_sql("instructors", cx, if_exists="append", index=False)
            copy_df(cx, "quarters", quarters)
            copy_df(cx, "course_offerings", off)
            copy_df(cx, "grade_distributions", gd)
            pr = cat[cat.prereq_text.str.strip().str.len() > 0][["course_id", "prereq_text"]].rename(columns={"prereq_text": "text"})
            copy_df(cx, "prereq_raw", pr)
            mj = C.STAGED / "majors.json"
            if mj.exists():
                m = pd.read_json(mj, orient="records", dtype=False).drop(columns=["missing_courses"])
                copy_df(cx, "majors", m[["major_id", "name", "college", "parse_status", "parse_note", "n_rules",
                                        "n_unsupported", "requirements"]])
                copy_df(cx, "major_requirements", pd.read_parquet(C.STAGED / "major_requirements.parquet"))
            if len(api):
                sec = api.assign(instructor_id=api.instructor.map(imap)).drop(columns=["instructor", "title", "units"])
                copy_df(cx, "sections", sec)
            cx.execute(text((C.SQL_DIR / "views.sql").read_text())) if (C.SQL_DIR / "views.sql").exists() else None
        counts = {}
        with eng.connect() as cx:
            for t in ("subjects", "courses", "instructors", "quarters", "course_offerings",
                      "sections", "grade_distributions", "prereq_raw", "majors", "major_requirements"):
                counts[t] = cx.execute(text(f"select count(*) from {t}")).scalar()
        record("load_clean", **{f"rows_{k}": v for k, v in counts.items()})
        log.info("loaded: %s", counts)


if __name__ == "__main__":
    load_all()
