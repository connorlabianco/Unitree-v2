"""Export the demo site's data into site/data/. Needs the Postgres database (DATABASE_URL) and reports/*.json.

    python scripts/export_static.py

Writes (relative to site/):
  data/planner.json               majors, prerequisite trees, offering probabilities and GPA forecasts for site/engine.js
  data/degrees.json               requirement sheets, GE tags and registration limits for site/degree.js (unitree/etl/degrees.py)
  data/instructors.json           instructor grade gaps (scripts/instructor_grades.py)
  data/schedule.json              published schedule, seat counts and how often courses fill (scripts/update_schedule.py)
  data/courses/index.json         [course_id, title, units] for the search box
  data/courses/<SUBJECT>.json     course records, loaded on demand (course-level aggregates only)
  data/courses/search_text.json   prerequisite text for search, loaded on demand
  data/results.json               measured numbers from reports/*.json, each labelled with its source file
  data/manifest.json              counts and source files

No course descriptions, discussion sections, rooms or student rows are written. Names appear only in instructors.json and schedule.json."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine, text  # noqa: E402

from unitree import config as C  # noqa: E402
from unitree.etl import degrees  # noqa: E402
from unitree.planner.plan import PROB_THRESHOLD  # noqa: E402
from unitree.prereq.tree import clean_text, course_ids  # noqa: E402
from unitree.api import main as API  # noqa: E402

SITE = ROOT / "site"
QN = {"1": "Winter", "2": "Spring", "3": "Summer", "4": "Fall"}


def rnd(x, nd=4):
    """Round floats recursively (keeps the JSON small); leaves everything else untouched."""
    if isinstance(x, float):
        return round(x, nd)
    if isinstance(x, dict):
        return {k: rnd(v, nd) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [rnd(v, nd) for v in x]
    return x


def dump(path: Path, obj) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    s = json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    path.write_text(s, encoding="utf-8")
    return len(s.encode())


def shard_of(course_id: str) -> str:
    """Subject shard name. MUST match shardOf() in site/app.js (tests/test_static_site.py checks every course)."""
    subj = course_id.rsplit(" ", 1)[0] if " " in course_id else course_id
    return re.sub(r"[^A-Za-z0-9]+", "_", subj).strip("_") or "X"


def qlabel(code: str) -> str:
    return f"{QN[code[4]]} {code[:4]}"


def num(x):
    return None if x is None else float(x)


def pct(x, nd=1):
    return f"{100 * x:.{nd}f}%"


def load_report(name: str):
    f = C.REPORTS / f"{name}.json"
    return json.loads(f.read_text()) if f.exists() else None


def pack_tree(tree):
    """Compact prerequisite tree; the format is documented in site/engine.js."""
    if "op" in tree:
        return {"o": tree["op"], "a": [pack_tree(a) for a in tree["args"]]}
    if "course" in tree:
        if tree.get("concurrent") or tree.get("min_grade"):
            return [tree["course"], int(bool(tree.get("concurrent"))), tree.get("min_grade") or 0]
        return tree["course"]
    return {"x": clean_text(tree["other"])}


def pack_prob(p: float) -> float:
    """Four decimals, without letting rounding move a probability across the planner's 0.5 threshold."""
    r = round(p, 4)
    return r if (r >= PROB_THRESHOLD) == (p >= PROB_THRESHOLD) else 0.4999


def planner_data(d) -> dict:
    """Everything the browser planner (site/engine.js) needs. The published schedule is not included, so every modelled quarter
    uses the offering model."""
    quarters = sorted(d.pred_quarters)
    modelled = {c for c, _ in d.prob}
    courses = {}
    for c in sorted(d.known):
        hist = [round(3 * d.hist.get((c, q), 0)) for q in (1, 2, 3, 4)]
        tree = d.trees.get(c)
        row = [d.meta[c]["title"] or "", d.units.get(c, 0), int(c in d.catalog) + 2 * int(c in d.new_courses),
               [pack_prob(d.prob.get((c, q), 0.0)) for q in quarters] if c in modelled else 0,
               hist if any(hist) else 0, list(d.gpa[c]) if c in d.gpa else 0, pack_tree(tree) if tree else 0]
        while len(row) > 3 and not row[-1]:
            row.pop()
        courses[c] = row
    recal = load_report("schedule_risk_recal")
    with API.STATE["eng"].connect() as cx:
        notes = {r[0]: r[1] for r in cx.execute(text("select major_id, parse_note from majors"))}
    majors = [dict(id=k, name=m["name"], status=m["status"], **(dict(reason=notes.get(k) or "unknown reason") if m["status"] == "failed" else dict(tree=m["tree"])))
              for k, m in sorted(d.majors.items(), key=lambda kv: (kv[1]["name"], kv[0]))]
    return dict(quarters=quarters, courses=courses, majors=majors, gpa_subject=d.gpa_subject, gpa_global=d.gpa_global,
                recal=dict(x=recal["x"], y=recal["y"]), risk_status=load_report("schedule_risk")["label_plan_risk"])


def simplify(tree):
    """Compact the prerequisite tree (drop false/None attributes)."""
    if tree is None:
        return None
    if "op" in tree:
        return {"op": tree["op"], "args": [simplify(a) for a in tree["args"]]}
    if "course" in tree:
        o = {"course": tree["course"]}
        if tree.get("min_grade"):
            o["min_grade"] = tree["min_grade"]
        if tree.get("concurrent"):
            o["concurrent"] = True
        return o
    return {"other": clean_text(tree["other"])}


def export_courses(out: Path, extra: set) -> dict:
    d, eng = API.D(), API.STATE["eng"]

    def rows(sql):
        with eng.connect() as cx:
            return [dict(r._mapping) for r in cx.execute(text(sql))]

    crs = rows("select course_id, title, description, units_min, units_max, in_catalog from courses")
    keep = {c["course_id"] for c in crs if c["in_catalog"]} | extra
    prereq_txt = {r["course_id"]: r["text"] for r in rows("select course_id, text from prereq_raw")}
    grades = {r["course_id"]: r for r in rows(
        """select course_id, n_students, n_quarters, hidden, gpa, gpa_lo, gpa_hi,
                  pct_a, pct_a_lo, pct_a_hi from grade_stats where level = 'course'""")}  # course level ONLY
    fc = {r["course_id"]: r for r in rows(
        "select course_id, expected_gpa, lo80, hi80, lo90, hi90, mean_class_size, last_graded_quarter, method from gpa_forecasts")}
    off: dict = {}
    for r in rows("select course_id, quarter_code, prob, predicted from offering_predictions order by course_id, quarter_code"):
        off.setdefault(r["course_id"], []).append([r["quarter_code"], round(float(r["prob"]), 3), bool(r["predicted"])])
    bott = {r["course_id"]: r for r in rows("select course_id, direct_dependents, transitive_dependents from v_bottleneck_courses")}

    shards: dict[str, dict] = {}
    index, texts = [], {}
    for c in sorted(crs, key=lambda c: c["course_id"]):
        cid = c["course_id"]
        if cid not in keep:
            continue
        units = [num(c["units_min"]), num(c["units_max"])]
        units = units[0] if units[0] == units[1] else units
        rec: dict = {"t": c["title"], "u": units}
        if prereq_txt.get(cid):
            rec["p"] = prereq_txt[cid].strip()
        if not c["in_catalog"]:
            rec["nc"] = 1  # named in a prerequisite but not in the current catalog
        tr = simplify(d.trees.get(cid))
        if tr:
            rec["tr"] = tr
        g = grades.get(cid)
        if g:
            rec["g"] = ({"hidden": True, "n": g["n_students"]} if g["hidden"] else
                        rnd({"n": g["n_students"], "nq": g["n_quarters"], "gpa": num(g["gpa"]), "lo": num(g["gpa_lo"]),
                             "hi": num(g["gpa_hi"]), "pa": num(g["pct_a"]), "pa_lo": num(g["pct_a_lo"]),
                             "pa_hi": num(g["pct_a_hi"])}))
        f = fc.get(cid)
        if f and f["expected_gpa"] is not None:
            rec["f"] = rnd({"e": num(f["expected_gpa"]), "lo80": num(f["lo80"]), "hi80": num(f["hi80"]), "lo90": num(f["lo90"]),
                            "hi90": num(f["hi90"]), "size": num(f["mean_class_size"]), "last": f["last_graded_quarter"], "m": f["method"]}, 3)
        if cid in off:
            rec["o"] = off[cid]
        b = bott.get(cid)
        if b and b["transitive_dependents"]:
            rec["dep"] = [int(b["direct_dependents"]), int(b["transitive_dependents"])]
        shards.setdefault(shard_of(cid), {})[cid] = rec
        index.append([cid, c["title"] or "", units])
        if rec.get("p") and rec["p"].strip().lower() != "none":
            texts[cid] = rec["p"]
    cdir = out / "courses"
    sizes = {name: dump(cdir / f"{name}.json", recs) for name, recs in shards.items()}
    sizes["index"] = dump(cdir / "index.json", index)
    sizes["search_text"] = dump(cdir / "search_text.json", texts)
    return dict(n_courses=len(index), n_shards=len(shards), n_with_grades=sum(1 for s in shards.values() for r in s.values() if "g" in r),
                n_with_forecast=sum(1 for s in shards.values() for r in s.values() if "f" in r),
                n_with_offering=sum(1 for s in shards.values() for r in s.values() if "o" in r),
                n_with_prereq_tree=sum(1 for s in shards.values() for r in s.values() if "tr" in r),
                bytes=sum(sizes.values()))


def build_results() -> dict:
    """Every number on the Results page is composed here from reports/*.json (the same artifacts the README uses)."""
    R = {n: load_report(n) for n in ("pipeline", "offering", "offering_union_check", "gpa_forecast", "grades", "planner",
                                     "prereq_eval", "prereq_auto_eval", "schedule_risk", "external_checks", "degree_planner", "instructor_grades", "schedule", "finish_dates")}
    n_ = lambda x: f"{int(x):,}"  # noqa: E731
    sections, headline = [], []

    o = R["offering"]
    if o:
        t, base = o["test"]["hist_gbm_cal"], o["test"][o["strongest_baseline_on_validation"]]
        lo, hi = o["log_loss_diff_model_minus_baseline_ci95"]
        src = "reports/offering.json"
        headline.append(dict(label="Offering model, test log loss", value=f"{t['log_loss']:.3f}", sub=f"vs {base['log_loss']:.3f} for the best simple baseline "
                                                                                                    f"(difference {o['log_loss_diff_model_minus_baseline']:+.3f}, 95% CI [{lo:+.3f}, {hi:+.3f}])", source=src))
        headline.append(dict(label="Offering model, calibration error (ECE)", value=f"{t['ece']:.3f}", sub=f"on {n_(t['n'])} held-out course-quarters", source=src))
        rows = []
        names = [("hist_gbm_cal", "Gradient boosting, isotonic-calibrated (shipped)"), ("logreg_cal", "Logistic regression, calibrated"),
                 ("laplace_freq", "Baseline: smoothed same-quarter frequency"), ("same_quarter_freq_3y", "Baseline: same quarter in last 3 years"),
                 ("same_quarter_last_year", "Baseline: same quarter last year")]
        for k, lab in names:
            if k in o["test"]:
                r = o["test"][k]
                rows.append([lab, f"{r['log_loss']:.4f}", f"{r['brier']:.4f}", f"{r['ece']:.4f}", f"{r['pr_auc']:.3f}", f"{r['auc']:.3f}"])
        hz = o["shipped_vs_best_baseline_by_horizon"]
        top = t["reliability"][-1]
        notes = [f"Rolling-origin backtest: a model is refit each year at the Winter cutoff, used for that year's Winter and Fall cutoffs ({len(o['backtest_cutoffs'])} cutoffs in all), and predicts 1 to {max(o['horizons'])} quarters ahead using only data up to the cutoff. "
                 f"Test targets run from {qlabel(o['test_targets'][0])} to {qlabel(o['test_targets'][1])}: {n_(o['test_rows'])} course-quarter rows, {n_(o['test_courses'])} courses, {pct(t['positive_rate'])} offered.",
                 f"The log-loss interval excludes zero at {sum(1 for v in hz.values() if v['ci95'][1] < 0)} of {len(hz)} horizons (course-clustered bootstrap).",
                 f"Calibration at the top is imperfect: the {top['lo']:.1f} to {top['hi']:.1f} bin predicts {top['mean_p']:.3f} but {top['frac_pos']:.3f} were observed."]
        u = R["offering_union_check"]
        if u:
            ulo, uhi = u["log_loss_diff_model_minus_baseline_ci95"]
            notes.append(f"Secondary check with grade records plus API schedules as labels: model log loss {u['test']['model']['log_loss']:.4f} vs "
                         f"{u['test'][u['strongest_baseline_on_validation']]['log_loss']:.4f} for the baseline, difference 95% CI [{ulo:+.4f}, {uhi:+.4f}] (reports/offering_union_check.json).")
        sections.append(dict(id="offering", title="Offering prediction (will this course run?)", source=src,
                             table=dict(columns=["Method", "Log loss", "Brier", "ECE", "PR-AUC", "ROC-AUC"], rows=rows), notes=notes))
        caveats_offering = o.get("label_caveats", [])
    else:
        caveats_offering = []

    g = R["gpa_forecast"]
    if g:
        src = "reports/gpa_forecast.json"
        h1, h4 = g["horizons"]["1"], g["horizons"]["4"]
        headline.append(dict(label="GPA forecast, 80% interval coverage on test", value=pct(float(h1["interval_coverage_test"]["80"])),
                             sub=f"90% intervals cover {pct(float(h1['interval_coverage_test']['90']))}; h=1 quarter ahead, split-conformal", source=src))
        headline.append(dict(label="GPA forecast MAE (1 quarter ahead)", value=f"{h1['test']['model']['mae']:.3f}",
                             sub=f"GPA points; ties a shrinkage formula one quarter ahead (MAE {h1['test']['shrunk']['mae']:.3f}); target SD {h1['test_weighted_target_sd']:.2f}", source=src))
        rows = []
        names = {"model": "Gradient boosting", "shrunk": "Shrunk recency-weighted mean", "last_offering": "Last offering's mean",
                 "course_mean": "Course's all-time mean", "subject_mean": "Subject x level mean"}
        for h, v in g["horizons"].items():
            for k in ("model", "shrunk", "last_offering", "course_mean", "subject_mean"):
                r = v["test"][k]
                rows.append([f"{h} quarter{'s' if h != '1' else ''}", names[k] + (" (shipped)" if k == v["chosen"] else ""), f"{r['mae']:.3f}", f"{r['rmse']:.3f}"])
        sel = h1["selection"]["requirement_pools"]
        notes = [f"Target: enrollment-weighted mean GPA of a course in a quarter ({n_(g['n_course_quarters'])} course-quarters, {n_(g['n_courses'])} courses). "
                 f"Test quarters: {', '.join(qlabel(x) for x in g['windows']['test'])}.",
                 f"Paired bootstrap 95% CI for the MAE difference, model minus best baseline on validation (h=1): [{h1['model_minus_best_baseline_mae_ci95'][0]:+.4f}, {h1['model_minus_best_baseline_mae_ci95'][1]:+.4f}]. "
                 "An interval that includes zero means the model and the baseline are not distinguishable.",
                 f"Intervals cover {pct(float(h1['interval_coverage_test']['80']))} / {pct(float(h1['interval_coverage_test']['90']))} (80% / 90% nominal) at h=1 and "
                 f"{pct(float(h4['interval_coverage_test']['80']))} / {pct(float(h4['interval_coverage_test']['90']))} at h=4.",
                 f"Choosing among interchangeable courses by forecast gains {sel['model']['mean_gain']:+.3f} GPA over random choice (95% CI [{sel['model']['ci95'][0]:+.3f}, {sel['model']['ci95'][1]:+.3f}]), "
                 f"capturing {pct(sel['model']['capture_of_oracle'], 0)} of the best possible choice, over {sel['n_pools']} requirement pools ({sel['n_cells']} pool-quarters)."]
        sections.append(dict(id="gpa", title="Course GPA forecast", source=src,
                             table=dict(columns=["Horizon", "Predictor", "Weighted MAE", "Weighted RMSE"], rows=rows), notes=notes))
        caveats_gpa = g.get("caveats", [])
    else:
        caveats_gpa = []

    ev, auto = R["prereq_eval"], R["prereq_auto_eval"]
    if ev or auto:
        src = "reports/prereq_eval.json" + (", reports/prereq_auto_eval.json" if auto else "")
        rows, notes = [], []
        for r in (ev or []):
            ci = r["ci95"]
            rows.append([r["parser"], r["split"], str(r["n"]), f"{r['exact_match_pct']:.1f}% [{ci['exact_match_pct'][0]:.1f}, {ci['exact_match_pct'][1]:.1f}]",
                         f"{r['rel_f1']:.3f} [{ci['rel_f1'][0]:.3f}, {ci['rel_f1'][1]:.3f}]", f"{r['leaf_f1']:.3f} [{ci['leaf_f1'][0]:.3f}, {ci['leaf_f1'][1]:.3f}]", f"{r['attr_accuracy']:.3f}"])
        if ev:
            r0 = next((r for r in ev if r["parser"] == "rules" and "held-out 3" in r["split"]), None) or next((r for r in ev if r["parser"] == "rules" and "held-out" in r["split"]), ev[0])
            ci = r0["ci95"]["exact_match_pct"]
            headline.append(dict(label="Prerequisite parser, exact tree match", value=f"{r0['exact_match_pct']:.1f}%",
                                 sub=f"95% CI [{ci[0]:.1f}, {ci[1]:.1f}], n = {r0['n']}, {r0['label_source']}", source="reports/prereq_eval.json"))
            notes.append("Exact match compares the parser's whole AND/OR tree with a reference tree. Reference labels written by an LLM are 'silver', not human gold.")
        if auto:
            notes.append(f"Label-free check over every prerequisite string that contains course numbers ({n_(auto['n_strings'])} strings): the parser kept {pct(auto['number_recall'])} of the course numbers "
                         f"(recall) and {pct(auto['number_precision'], 2)} of the numbers in its trees appear in the text (precision); {auto['clean_strings_pct']:.1f}% of strings match exactly.")
        sections.append(dict(id="parser", title="Prerequisite parser accuracy", source=src,
                             table=dict(columns=["Parser", "Split", "n", "Exact match % [95% CI]", "Relation F1 [95% CI]", "Leaf F1 [95% CI]", "Attribute accuracy"], rows=rows), notes=notes))

    dp, fd = R["degree_planner"], R["finish_dates"]
    if dp:
        src, one, two = "reports/degree_planner.json", dp["groups"]["single"], dp["groups"]["double"]
        headline.append(dict(label="Full majors with a complete four-year plan", value=f"{one['complete']} of {one['plans']}",
                             sub=f"majors, general education, units and prerequisites; plans of any length for {n_(two['complete'])} of {n_(two['plans'])} random double majors", source=src))
        names = [("single", "Every full major, four-year target"), ("double", "Random double majors"), ("partway", "Random students partway through, on the published schedule"), ("enrolled", "Students already enrolled in 3 to 5 classes of the published quarter"),
                 ("choices", "Students who place classes themselves, set units for single quarters or pick a graduation quarter"), ("refusals", "Students who refuse a quarter of the suggestions"), ("transfer", "Transfer students with 105 units, one per major"), ("grades", "Every full major, higher past grades preferred")]
        used = one["sources"]
        sections.append(dict(id="degree", title="Full-degree planner", source=src, table=dict(columns=["Students", "Plans", "Complete"], rows=[[lab, n_(dp["groups"][k]["plans"]), n_(dp["groups"][k]["complete"])] for k, lab in names]),
                             notes=["Every plan is re-checked by separate code for prerequisite order, offerings, unit caps, each major's requirements, general education and unit totals. It is not UCSB's degree audit.",
                                    f"{one['advisor']} majors include a requirement whose sheet names no courses. The plan holds units for it and says to ask an advisor.",
                                    f"{n_(used.get('assumed', 0))} of {n_(sum(used.values()))} placed courses are assumed to run because grade records do not show them. The planner labels each one."]
                             + ([f"Finish dates, checked with an exact solver on {n_(fd['students'])} simulated plans: {n_(fd['earliest_by_units'] + fd['earliest_proved_by_solver'])} provably finish as early as their courses allow, and {n_(fd['could_finish_a_quarter_sooner'])} could end a quarter sooner. Other course choices are not ruled out."] if fd else [])))

    sc = R["schedule"]
    if sc:
        f = sc["filled_later_by_history"]
        sections.append(dict(id="full", title="Do classes that fill keep filling?", source="reports/schedule.json", table=dict(columns=["In earlier quarters", "Courses", f"Full in {qlabel(sc['tested_on'])}"], rows=[
            [lab, n_(f[k]["courses"]), pct(f[k]["filled"], 0)] for k, lab in (("usually", "Full at least two thirds of the time"), ("sometimes", "Full sometimes"), ("never", "Never full"))]),
            notes=[f"Full means at least {100 * sc['definition']['full_share_of_seats']:.0f}% of lecture seats taken. Classes under {sc['definition']['min_seats']} seats are left out. Counts are from the end of each quarter, so they do not show how fast a class filled."]))

    p = R["planner"]
    if p:
        src = "reports/planner.json"
        c, pa, gm = p["complete"], p["partial"], p.get("gpa_mode")
        tot_v, tot_m = c["valid"] + pa["valid"], c["majors"] + pa["majors"]
        headline.append(dict(label="Python API: majors with a rule-checked plan", value=f"{tot_v} of {tot_m}",
                             sub=f"major courses only; {c['valid']} of {c['majors']} fully parsed, {pa['valid']} of {pa['majors']} partially parsed (empty transcript, {p['max_units_per_quarter']} units/quarter max)", source=src))
        rows = [["Fully parsed requirements", str(c["majors"]), str(c["valid"]), f"{c['valid_pct']:.1f}%"],
                ["Partially parsed (only the parsed part is planned and checked)", str(pa["majors"]), str(pa["valid"]), f"{pa['valid_pct']:.1f}%"]]
        notes = [f"Measured with the published {qlabel(p['start_quarter'])} schedule. It covers major courses only. The planner on this site is the full-degree planner above.",
                 f"Plans start in {qlabel(p['start_quarter'])}. A separate rule-based checker (not UCSB's degree audit) re-checks prerequisite order, unit caps and requirement coverage for every plan.",
                 f"{p['plans_using_new_course_assumption']} of {tot_v} valid plans rely on the 'new catalog course is assumed offered' assumption and say so." if "plans_using_new_course_assumption" in p else ""]
        if gm:
            notes.append(f"GPA mode: {gm['valid_in_gpa_mode']} of {gm['majors_compared']} fully parsed majors keep a valid plan; {gm['plans_that_differ']} plans differ from the default. Where they differ, the forecast plan GPA changes by "
                         f"{gm['mean_expected_gpa_gain_where_different']:+.3f} on average at {gm['mean_extra_units_where_different']:+.2f} units and {gm['mean_extra_quarters_where_different']:+.2f} quarters. These are forecast GPAs, not realized grades.")
        sections.append(dict(id="planner", title="Major-course planner (Python API)", source=src,
                             table=dict(columns=["Majors", "Count", "Valid plans", "% valid"], rows=rows), notes=[n for n in notes if n]))

    r = R["schedule_risk"]
    if r:
        src = "reports/schedule_risk.json"
        cn, t, dsg = r["counts"], r["test"], r["design"]
        pb = t["paired_brier_diff_main_minus"]
        rows = []
        names = [("main", "Simulator, recalibrated (shipped)"), ("main_uncalibrated", "Simulator, uncalibrated"),
                 ("history_rule_mc", "Simulator fed by the history rule"), ("training_base_rate", "Constant: training slip rate"),
                 ("static_plan", "Static plan (never slips)"), ("laplace_mc", "Simulator, smoothed frequencies")]
        for k, lab in names:
            x = t[k]
            ci = f" [{x['brier']['ci95'][0]:.3f}, {x['brier']['ci95'][1]:.3f}]" if x["brier"].get("ci95") else ""
            diff = "" if k == "main" else f"{pb[k]['value']:+.3f} [{pb[k]['ci95'][0]:+.3f}, {pb[k]['ci95'][1]:+.3f}]"
            rows.append([lab, f"{x['brier']['value']:.3f}{ci}", f"{x['mean_p_slip']:.3f}", f"{x['reliability']['ece']:.3f}", diff])
        rc = r["recalibration"]
        headline.append(dict(label="Schedule-risk backtest, test replays", value=n_(cn["test_pairs"]),
                             sub=f"(major, start) replays over {cn['distinct_majors']} majors; only {cn['test_starts']} test start quarters, so intervals are wide. Status: {r['label_plan_risk']}", source=src))
        notes = [f"{n_(cn['eligible_pairs'])} (major, start) replays; {cn['validation_starts']} validation start quarters ({dsg['validation_start_years'][0]} to {dsg['validation_start_years'][1]}) and "
                 f"{cn['test_starts']} test start quarters ({dsg['test_start_years'][0]} to {dsg['test_start_years'][1]}). Start quarters overlap in time, so intervals resample start quarters.",
                 f"{pct(cn['static_plan_slip_rate']['test'])} of test plans slipped even without any simulation.",
                 f"The uncalibrated simulator was overconfident. A monotone correction fit on validation start quarters only lowered validation Brier from {rc['validation_brier_uncalibrated']:.3f} to "
                 f"{rc['validation_brier_recalibrated_crossfit']:.3f} (rule fixed in advance; nothing tuned on test).",
                 f"Status shown in the app: {r['label_plan_risk']}. " + "; ".join(r["reasons_not_validated"]) + "."]
        sections.append(dict(id="risk", title="Schedule-risk backtest (not graduation risk)", source=src,
                             table=dict(columns=["P(slip) forecast", "Test Brier (95% CI)", "Mean predicted slip", "ECE", "Brier difference, shipped minus this (95% CI)"], rows=rows), notes=notes))
        caveats_risk = r.get("caveats", []) + [r["limitation"]]
        n_starts = cn["test_starts"]
        status = r["label_plan_risk"]
    else:
        caveats_risk, n_starts, status = [], None, None

    gr, pl = R["grades"], R["pipeline"]
    if gr:
        src = "reports/grades.json"
        v = gr["shrinkage_validation"]
        headline.append(dict(label="Grade statistics reconstruction", value=f"{gr['reconstruction_check']['pct_rows_gpa_within_0p01']:.0f}%",
                             sub=f"of {n_(gr['reconstruction_check']['rows_checked'])} rows: GPA recomputed from per-grade counts matches the published average within 0.01", source=src))
        rows = [["Course-level cells with statistics", n_(gr["course_cells"])],
                ["Bootstrap draws per interval", n_(gr["bootstrap_draws"])],
                ["Cells hidden (fewer than %d students)" % gr["min_n_display"], f"{n_(gr['cells_hidden'])} of {n_(gr['rows'])}"],
                ["Out-of-time MSE, raw vs empirical-Bayes shrunk", f"{v['mse_raw']:.4f} vs {v['mse_shrunk']:.4f} ({n_(v['pairs'])} pairs)"]]
        sections.append(dict(id="grades", title="Grade statistics quality", source=src, table=dict(columns=["Check", "Result"], rows=rows),
                             notes=[]))
    ig = R["instructor_grades"]
    if ig:
        t = ig["test"]
        sections.append(dict(id="instructors", title="Do instructor grade gaps last?", source="reports/instructor_grades.json", table=dict(columns=["Check", "Result"], rows=[
            ["Instructor-course pairs tested, 2015 to 2021 against 2022 onward", n_(t["pairs"])],
            ["Correlation between earlier and later gaps (95% CI)", f"{t['correlation']:.2f} [{t['correlation_ci95'][0]:.2f}, {t['correlation_ci95'][1]:.2f}]"],
            ["Mean squared error, shrunk gap vs assuming none", f"{t['mse_shrunk_gap']:.4f} vs {t['mse_no_difference']:.4f}"],
            ["Later gaps inside the range shown", f"{pct(t['range80_coverage'])} (the range was set for 80%)"]]),
            notes=["A gap reflects grading and who enrolls, not teaching quality. Names are listed alphabetically on course pages."]))
    if pl:
        src = "reports/pipeline.json"
        rows = [["UCSB schedule classes ingested", n_(pl["api_stage"]["classes"])], ["UCSB schedule section rows", n_(pl["api_stage"]["section_rows"])],
                ["Grade-distribution rows", n_(pl["grades_stage"]["raw_rows"])], ["Catalog courses (current)", n_(pl["catalog_stage"]["courses"])],
                ["Subjects", n_(pl["catalog_stage"]["subjects"])], ["Degree programs processed", n_(pl["majors_stage"]["programs"])],
                ["Prerequisite strings parsed", n_(pl["prereq_parse"]["strings"])],
                ["Prerequisite graph nodes / edges", f"{n_(pl['prereq_parse']['nodes'])} / {n_(pl['prereq_parse']['edges'])}"],
                ["Cycles among mandatory prerequisite edges", n_(pl["prereq_parse"]["mandatory_cycles"])],
                ["Full pipeline runtime (cached raw responses)", f"{pl['pipeline_total']['runtime_s']} s"]]
        headline.insert(0, dict(label="Prerequisite strings parsed into AND/OR trees", value=n_(pl["prereq_parse"]["strings"]),
                                sub=f"{n_(pl['prereq_parse']['nodes'])} nodes, {n_(pl['prereq_parse']['edges'])} edges; {pl['prereq_parse']['mandatory_cycles']} mandatory cycles", source=src))
        sections.append(dict(id="scale", title="Data and pipeline scale", source=src, table=dict(columns=["Item", "Value"], rows=rows),
                             notes=["Reproducible end to end: ETL, parsing, models, planner and these reports are regenerated by the pipeline."]))
    ext = R["external_checks"]
    if ext:
        lc, up = ext["live_catalog"], ext["ucsbplat"]
        sections.append(dict(id="external", title="Cross-checks against external sources", source="reports/external_checks.json",
                             table=dict(columns=["Check", "Result"], rows=[
                                 [f"Prerequisite text identical to the live catalog (sample of {ext['sample_size']} courses)", f"{lc['identical']} of {lc['identical'] + lc['different']} compared ({lc['unavailable']} had no page)"],
                                 ["Same prerequisite course set as a student-built site", f"{up['same_course_set']} of {up['n']} ({up['unavailable']} had no page)"],
                                 ["Same AND/OR structure as that site", f"{up['same_structure']} of {up['n']}"]]),
                             notes=[]))

    caveats = [dict(text=c, source="reports/offering.json") for c in caveats_offering]
    caveats += [dict(text=c, source="reports/gpa_forecast.json") for c in caveats_gpa]
    if R["prereq_eval"]:
        caveats.append(dict(text="Parser reference labels are 'silver' (" + R["prereq_eval"][0]["label_source"].split("(")[-1].rstrip(")") + "). The exact-match figure is not a human-verified accuracy.", source="reports/prereq_eval.json"))
    if status is not None:
        caveats.append(dict(text=f"Schedule risk is labelled '{status}'. It describes past offering patterns only; it is not the chance that a student graduates and it ignores seats, waitlists, grades and petitions.", source="reports/schedule_risk.json"))
        caveats.append(dict(text=f"The schedule-risk backtest has only {n_starts} test start quarters, so its intervals are wide and the evidence is thin.", source="reports/schedule_risk.json"))
    caveats += [dict(text=c, source="reports/schedule_risk.json") for c in caveats_risk]
    seen, uniq = set(), []
    for c in caveats:
        if c["text"] not in seen:
            seen.add(c["text"])
            uniq.append(c)
    return dict(headline=headline, sections=sections, caveats=uniq,
                sources=sorted(f"reports/{n}.json" for n, v in R.items() if v is not None))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--site", default=str(SITE), help="output directory (default: site/)")
    a = ap.parse_args(argv)
    site = Path(a.site)
    out = site / "data"
    eng = create_engine(C.DATABASE_URL, pool_pre_ping=True)
    API.STATE["eng"] = eng
    API.STATE["data"] = API.load_data(eng)
    API.STATE["planner"] = API.Planner(API.STATE["data"])
    d = API.D()

    data = planner_data(d)
    sheets, kept = degrees.build(), {f: (out / f).read_bytes() for f in ("instructors.json", "schedule.json")}   # read before the old files are removed
    if out.exists():
        shutil.rmtree(out)
    size = dump(out / "planner.json", data)
    dump(out / "degrees.json", sheets)
    for f, b in kept.items():
        (out / f).write_bytes(b)
    cinfo = export_courses(out, {c for c in d.known if c not in d.catalog and c in {x for t in d.trees.values() for x in course_ids(t)}})
    res = build_results()
    dump(out / "results.json", res)

    manifest = dict(generated_utc=dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), first_quarter=data["quarters"][0], last_quarter=data["quarters"][-1],
                    n_majors=sum(any(s["kind"] == "ud" for s in m["sections"]) for m in sheets["majors"]), courses=cinfo, planner_bytes=size, report_sources=res["sources"])
    dump(out / "manifest.json", manifest)
    total = sum(f.stat().st_size for f in site.rglob("*") if f.is_file())
    nfiles = sum(1 for f in site.rglob("*") if f.is_file())
    print(f"majors: {manifest['n_majors']}; courses: {cinfo['n_courses']} in {cinfo['n_shards']} shards")
    print(f"site: {nfiles} files, {total / 1e6:.2f} MB uncompressed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
