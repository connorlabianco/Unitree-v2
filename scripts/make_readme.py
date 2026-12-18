"""Generate README.md from docs/readme_head.md, docs/readme_tail.md and reports/*.json.

    python scripts/make_readme.py

Data coverage is queried from the database when it is reachable and saved to reports/coverage.json; otherwise the saved
copy is used.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.exc import SQLAlchemyError  # noqa: E402

from unitree import config as C  # noqa: E402
from unitree.ids import index_to_code  # noqa: E402

QN = {"1": "Winter", "2": "Spring", "3": "Summer", "4": "Fall"}


def j(name: str):
    return json.loads((C.REPORTS / f"{name}.json").read_text())


def n(x) -> str:
    return f"{int(x):,}"


def pct(x, d: int = 1) -> str:
    return f"{100 * x:.{d}f}%"


def qlabel(code: str) -> str:
    return f"{QN[code[4]]} {code[:4]}"


def ci(a, d: int = 3) -> str:
    return f"[{a[0]:+.{d}f}, {a[1]:+.{d}f}]"


def table(header: list[str], rows: list[list[str]]) -> str:
    return "\n".join("| " + " | ".join(r) + " |" for r in [header, ["---"] * len(header), *rows]) + "\n"


def db(sql: str) -> list[dict]:
    with create_engine(C.DATABASE_URL).connect() as cx:
        return [dict(r._mapping) for r in cx.execute(text(sql))]


def coverage_rows() -> list[dict]:
    def one(sql):
        return db(sql)[0]["v"]

    qs = db("select min(idx) lo, max(idx) hi, count(*) c from quarters")[0]
    m = db("select * from v_source_match")[0]
    rows = [
        ("Departments / subjects with at least one catalog course", n(one("select count(distinct subject_code) v from courses where in_catalog"))),
        ("Courses in the current catalog", n(one("select count(*) v from courses where in_catalog"))),
        ("Courses incl. those seen only in grade records", n(one("select count(*) v from courses"))),
        ("Quarters with data", f"{qs['c']} ({qlabel(index_to_code(qs['lo']))} to {qlabel(index_to_code(qs['hi']))})"),
        ("Grade records (course x instructor x quarter)", n(one("select count(*) v from grade_distributions"))),
        ("Instructors", n(one("select count(*) v from instructors"))),
        ("Course-quarter offerings", n(one("select count(*) v from course_offerings"))),
        ("Majors / programs parsed", n(one("select count(*) v from majors"))),
        ("Prerequisite strings parsed", n(one("select count(*) v from prereq_raw"))),
        ("Grade rows whose course ID matches the catalog", f"{pct(m['grade_rows_in_catalog'] / m['grade_rows'])} ({n(m['grade_rows_in_catalog'])} of {n(m['grade_rows'])})"),
        ("Distinct grade-record courses found in the catalog", f"{pct(m['grade_courses_in_catalog'] / m['grade_courses'])} ({n(m['grade_courses_in_catalog'])} of {n(m['grade_courses'])})"),
    ]
    if one("select count(*) v from course_offerings where in_api"):
        r = db("select count(*) n, sum(c.in_catalog::int) k from course_offerings o join courses c using (course_id) where o.in_api")[0]
        rows.append(("API course-quarters whose course ID matches the catalog", f"{pct(r['k'] / r['n'])} ({n(r['k'])} of {n(r['n'])})"))
        rows.insert(5, ("Class sections (UCSB API)", n(one("select count(*) v from sections"))))
    return [dict(measure=a, value=b) for a, b in rows]


def load_coverage() -> list[dict]:
    try:
        return coverage_rows()
    except SQLAlchemyError:
        return j("coverage")


def results(coverage: list[dict]) -> str:
    cov = {r["measure"]: r["value"] for r in coverage}
    sections = cov.get("Class sections (UCSB API)")
    o, g, pl, sr, pe, e = (j(k) for k in ("offering", "gpa_forecast", "planner", "schedule_risk", "prereq_eval", "engineering_stats"))
    m, b = o["test"]["hist_gbm_cal"], o["test"][o["strongest_baseline_on_validation"]]
    h1 = g["horizons"]["1"]
    sel = h1["selection"]["requirement_pools"]["model"]
    h3 = next(r for r in pe if "held-out 3" in r["split"])
    c, pa, rt, dp = pl["complete"], pl["partial"], sr["test"], j("degree_planner")
    one, two = dp["groups"]["single"], dp["groups"]["double"]
    rows = [
        ["Data pipeline", f"{cov['Courses in the current catalog']} catalog courses in {cov['Departments / subjects with at least one catalog course']} subjects, {cov['Grade records (course x instructor x quarter)']} grade records{f' and {sections} class sections' if sections else ''}, spanning {cov['Quarters with data'].replace(' (', ' quarters (')}"],
        ["Offering prediction", f"Log loss **{m['log_loss']:.3f}** vs {b['log_loss']:.3f} for the best baseline, ROC-AUC {m['auc']:.3f} vs {b['auc']:.3f}, calibration error {m['ece']:.3f} vs {b['ece']:.3f}, on {n(o['test_rows'])} held-out predictions"],
        ["Prerequisite parser", f"**{h3['exact_match_pct']:.1f}%** exact AND/OR tree match on {h3['n']} held-out strings (95% CI {h3['ci95']['exact_match_pct'][0]:.0f} to {h3['ci95']['exact_match_pct'][1]:.0f}), edge precision {h3['rel_precision']:.3f}, recall {h3['rel_recall']:.3f}; LLM-written labels"],
        ["Degree planner", f"Complete four-year plans (major, general education, {one['units']['median']:.0f}+ units, prerequisites) for **{one['complete']} of {one['plans']}** full majors, and complete plans of any length for {n(two['complete'])} of {n(two['plans'])} random double majors, each re-checked by separate code; {dp['plan_ms']['median']:.0f} ms median in the browser engine"],
        ["Major-course planner (API)", f"Plans that pass a rule-based checker for **{c['valid']} of {c['majors']}** fully parsed majors ({c['valid_pct']:.1f}%) and {pa['valid']} of {pa['majors']} partially parsed ones ({pa['valid_pct']:.1f}%)"],
        ["GPA forecast", f"80% / 90% intervals cover {pct(h1['interval_coverage_test']['80'])} / {pct(h1['interval_coverage_test']['90'])} of held-out cases; choosing among interchangeable courses by forecast gains {sel['mean_gain']:+.3f} GPA over a random choice, 95% CI {ci(sel['ci95'])}"],
        ["Schedule risk", f"Brier {rt['main']['brier']['value']:.3f} vs {rt['training_base_rate']['brier']['value']:.3f} for a constant base rate, on {n(sr['counts']['test_pairs'])} replayed plans"],
        ["Service", f"Full Computer Science plan in {e['api_latency']['plan_cs_bs']['median_ms']} ms median, {e['api_latency']['plan_cs_bs']['p95_ms']} ms p95 (in-process, no network); {e['tests_collected']} automated tests"],
    ]
    return table(["Component", "Measured result"], rows)


def prereq() -> str:
    p, ev, aa, auto = j("pipeline")["prereq_parse"], j("prereq_eval"), j("annotator_agreement"), j("prereq_auto_eval")
    s = (f"{n(p['strings'])} free-text prerequisites are parsed into AND/OR trees ({n(p['nodes'])} nodes, {n(p['edges'])} edges) with minimum grades, concurrent enrollment and \"or equivalent\". "
         f"The graph has {n(p['mandatory_cycles'])} cycles among mandatory prerequisites, and {pct(p['course_refs_in_courses_table'] / p['course_refs'])} of referenced courses exist in the courses table.\n\n")
    rows = []
    for r in ev:
        c = r["ci95"]["exact_match_pct"]
        rows.append([r["split"].replace("silver ", "").capitalize(), str(r["n"]), f"{r['exact_match_pct']:.1f}% [{c[0]:.1f}, {c[1]:.1f}]",
                     f"{r['rel_precision']:.3f}", f"{r['rel_recall']:.3f}", f"{r['leaf_f1']:.3f}", f"{r['attr_accuracy']:.3f}"])
    s += table(["Label set", "Strings", "Exact tree match (95% CI)", "AND/OR edge precision", "AND/OR edge recall", "Course-set F1", "Attribute accuracy"], rows)
    s += (f"\nResults are for the rule-based parser. The labels were written by an LLM from the text alone and are not human-verified. A second LLM labelled held-out set 3 independently: the two label sets agree exactly on "
          f"{aa['annotator_exact_agreement_pct']:.0f}% of strings, and the parser scores {aa['parser_vs_annotator_B']['exact_match_pct']:.1f}% against the second set. "
          f"A label-free check over all {n(auto['n_strings'])} strings with course numbers finds {pct(auto['number_recall'])} recall and {pct(auto['number_precision'], 2)} precision for those numbers.\n\n"
          "An LLM parser and a hybrid (rules first, LLM on flagged strings) are implemented but not scored: scoring them on LLM-written labels would be circular. `data/gold_prereqs.json`, if added, is used as a human gold set for all three. "
          "Failure examples are in `reports/prereq_eval.json`.\n")
    return s


def offering() -> str:
    o, xt, ab, ms = j("offering"), j("offering_extras"), j("offering_ablation"), j("offering_multi_seed")
    t = o["test"]
    s = (f"A calibrated gradient-boosting model predicts whether a course runs 1 to {max(o['horizons'])} quarters ahead. The split is by time: the model is refit every year on past quarters only, calibrated on {qlabel(o['validation_targets'][0])} to {qlabel(o['validation_targets'][1])}, "
         f"and tested on {qlabel(o['test_targets'][0])} to {qlabel(o['test_targets'][1])} ({n(o['test_rows'])} course-quarter predictions, {n(o['test_courses'])} courses, {pct(t['hist_gbm_cal']['positive_rate'])} offered).\n\n")
    names = [("hist_gbm_cal", "**Gradient boosting (shipped)**"), ("logreg_cal", "Logistic regression"), ("laplace_freq", "Baseline: smoothed same-quarter frequency"),
             ("same_quarter_freq_3y", "Baseline: same quarter, last 3 years"), ("same_quarter_last_year", "Baseline: same quarter last year")]
    rows = [[lab, *(f"{t[k][f]:.3f}" for f in ("log_loss", "brier", "ece", "auc", "pr_auc", "precision", "recall", "f1"))] for k, lab in names]
    base = t["hist_gbm_cal"]["positive_rate"]   # every course in the population has run before, so this baseline always says yes
    rows.append(["Baseline: offered if ever offered", "-", "-", "-", "0.500", f"{base:.3f}", f"{base:.3f}", "1.000", f"{2 * base / (1 + base):.3f}"])
    s += table(["Method", "Log loss", "Brier", "ECE", "ROC-AUC", "PR-AUC", "Precision", "Recall", "F1"], rows)
    qb = xt["log_loss_diff_vs_calibrated_baseline"]["quarter_block"]
    lc = xt["models"]["laplace_isotonic_calibrated"]
    f3 = t["same_quarter_freq_3y"]["f1"]
    s += (f"\nLog loss improves on the best baseline by {-o['log_loss_diff_model_minus_baseline']:.3f} (95% CI of the difference {ci(o['log_loss_diff_model_minus_baseline_ci95'])}, course-clustered), and the interval excludes zero at all {len(o['shipped_vs_best_baseline_by_horizon'])} horizons. "
          f"Giving the baseline the same calibration step lowers its log loss to {lc['log_loss']:.3f} and its ECE to {lc['ece']:.3f}; the model is still better by {-qb['diff']:.3f} {ci(qb['ci95'])} (quarter-block bootstrap). "
          f"At a 0.5 threshold F1 is about the same as the 3-year frequency baseline ({t['hist_gbm_cal']['f1']:.3f} vs {f3:.3f}); the gain is in ranking and calibrated probabilities, which the planner uses.\n")
    lab = {"drop_same_quarter_history": "Same-quarter history", "drop_recent_activity": "Recent activity", "drop_enrollment": "Enrollment size and trend",
           "drop_instructor": "Instructor activity", "drop_course_attributes": "Course level and subject"}
    rows = [[lab[k], f"{v['log_loss_calibrated']:.4f}", f"{v['log_loss_minus_full']['diff']:+.4f} {ci(v['log_loss_minus_full']['ci95'], 4)}"] for k, v in ab["variants"].items() if k != "full"]
    s += "\n**Feature ablation** (one group of inputs removed, model refit)\n\n" + table(["Inputs removed", "Test log loss", "Change (95% CI)"], rows)
    desc = {"shipped": "Shipped: up to 1.5M rows, 150 trees", "uncapped": "All rows, 150 trees", "uncapped_big_a": "All rows, 300 larger trees"}
    rows = []
    for k, d in desc.items():
        v = ms["summary"][k]
        c = ms["comparisons"].get(f"{k} - shipped", {}).get("test")
        rows.append([d, f"{v['test_log_loss']['mean']:.4f} ({v['test_log_loss']['sd']:.4f})", f"{v['test_ece']['mean']:.4f}", f"{c['diff']:+.4f} {ci(c['ci95_across_seeds'], 4)}" if c else "-"])
    s += f"\n**Training budget** ({len(ms['seeds_analysed'])} seeds per setting, run as parallel jobs on a Slurm cluster)\n\n" + table(["Setting", "Test log loss, mean (SD)", "ECE, mean", "Change (95% CI across seeds)"], rows)
    if all(ms["comparisons"][f"{k} - shipped"]["test"]["ci95_across_seeds"][0] < 0 < ms["comparisons"][f"{k} - shipped"]["test"]["ci95_across_seeds"][1] for k in ("uncapped", "uncapped_big_a")):
        s += "\nMore training data and larger trees gave no measurable improvement.\n"
    return s


def grades() -> str:
    g = j("grades")
    v, rc = g["shrinkage_validation"], g["reconstruction_check"]
    return (f"Average GPA and % A per course and per instructor, with {n(g['bootstrap_draws'])}-draw bootstrap 95% CIs and empirical-Bayes shrinkage toward the course mean. Cells with fewer than {g['min_n_display']} students are hidden ({n(g['cells_hidden'])} of {n(g['rows'])}).\n\n"
            + table(["Check", "Result"], [
                ["GPA recomputed from grade counts matches the published average", f"{rc['pct_rows_gpa_within_0p01']:.0f}% of {n(rc['rows_checked'])} rows"],
                [f"Out-of-time mean squared error, raw vs shrunk ({n(v['pairs'])} pairs)", f"{v['mse_raw']:.4f} vs {v['mse_shrunk']:.4f}"]]))


def gpa() -> str:
    g = j("gpa_forecast")
    h1, h4 = g["horizons"]["1"], g["horizons"]["4"]
    s = (f"Forecasts a course's mean GPA one and four quarters ahead ({n(g['n_course_quarters'])} course-quarters, {n(g['n_courses'])} courses; tested on {qlabel(g['windows']['test'][0])} to {qlabel(g['windows']['test'][-1])}). It describes a course average, not an individual student's grade.\n\n")
    names = {"model": "**Gradient boosting (shipped)**", "shrunk": "Shrunk recency-weighted mean", "last_offering": "Last offering's mean", "course_mean": "Course's all-time mean", "subject_mean": "Subject x level mean"}
    s += table(["Predictor", "MAE, 1 quarter", "RMSE, 1 quarter", "MAE, 4 quarters", "RMSE, 4 quarters"],
               [[lab, *(f"{h['test'][k][f]:.3f}" for h in (h1, h4) for f in ("mae", "rmse"))] for k, lab in names.items()])
    sel = h1["selection"]["requirement_pools"]
    s += (f"\nOne quarter ahead the model ties the shrinkage formula (MAE difference {ci(h1['model_minus_best_baseline_mae_ci95'], 4)}); four quarters ahead it is slightly better ({ci(h4['model_minus_best_baseline_mae_ci95'], 4)}). "
          f"Conformal 80% / 90% intervals cover {pct(h1['interval_coverage_test']['80'])} / {pct(h1['interval_coverage_test']['90'])} of test cases one quarter ahead and {pct(h4['interval_coverage_test']['80'])} / {pct(h4['interval_coverage_test']['90'])} four quarters ahead.\n\n"
          f"Choosing among interchangeable courses in {sel['n_pools']} real requirement pools ({sel['n_cells']} pool-quarters):\n\n")
    cn = {"model": "Forecast model", "shrunk": "Shrunk mean", "last_offering": "Last offering", "subject_mean": "Subject mean only"}
    s += table(["Choose by", "GPA gain over random choice (95% CI)", "Share of best possible gain"],
               [[lab, f"{sel[k]['mean_gain']:+.3f} {ci(sel[k]['ci95'])}", pct(sel[k]["capture_of_oracle"], 0)] for k, lab in cn.items() if k in sel])
    return s


def degree() -> str:
    d = j("degree_planner")
    g, cat = d["groups"], d["catalog"]
    one, src = g["single"], g["single"]["sources"]
    placed = sum(src.values())
    names = [("single", "Every full major, four-year target"), ("double", "Random double majors"), ("partway", "Random students partway through, some with two majors, on the published schedule"), ("enrolled", "Students already enrolled in 3 to 5 classes of the published quarter"), ("choices", "Students who place classes themselves, set units for single quarters or pick a graduation quarter"), ("refusals", "Students who refuse a quarter of the suggestions"), ("transfer", "Transfer students with 105 units, one per major"), ("grades", "Every full major, higher past grades preferred")]
    return ("The web app plans a whole degree: up to three majors, general education, 180 units (184 with a language course, or the engineering total), 60 upper-division units, the 8-unit limit on upper-division courses shared by two majors, electives and a target graduation quarter. Transfer students enter their units (up to 105) and can mark general education as done, which leaves American History and Institutions as IGETC does. By default their lower-division major courses and prerequisites are treated as done. Students can mark courses as taken, refuse a suggestion or swap it.\n\nStudents enter the classes they are enrolled in and the plan is built around them. An enrolled class stays even if it is full, restricted or missing a prerequisite on record. They can also put any class in any quarter, by name or by dragging it, and set the units of a single quarter. The plan is rebuilt around those choices and says what to check about them. When a graduation quarter does not fit, the app says why and offers changes it has tested.\n\n"
            + table(["Students", "Plans", "Complete"], [[lab, n(g[k]["plans"]), n(g[k]["complete"])] for k, lab in names])
            + "\nA plan is complete when a separate checker confirms prerequisite order, offerings, unit caps, every requirement of every major, general education and unit totals. The checker shares data and prerequisite logic with the planner, and is not UCSB's degree audit. Tests also damage plans on purpose to confirm it notices.\n\n"
            + finish_dates() +
            f"The {cat['programs']} catalog programs are {cat['full']} full majors, {cat['pre_majors']} pre-majors and {cat['without_requirements']} College of Creative Studies majors without structured requirements. {one['advisor']} majors include at least one requirement whose sheet names no courses; the plan holds units for it and says to ask an advisor. "
            f"Of {n(placed)} courses placed in the single-major plans, {pct(src['model'] / placed)} rest on the offering model, {pct(src['history'] / placed)} on a pattern in recent years, and {pct(src.get('assumed', 0) / placed)} are assumed to run because grade records do not show them. The app labels each one. Run `python scripts/check_degree_planner.py` to repeat this.\n")


def finish_dates() -> str:
    f = j("finish_dates")
    sure = f["earliest_by_units"] + f["earliest_proved_by_solver"]
    undecided = f" and {n(f['undecided'])} could not be decided" if f["undecided"] else ""
    return (f"Finish dates are checked with an exact solver (OR-Tools CP-SAT). Of {n(f['students'])} simulated plans, {n(sure)} ({pct(sure / f['students'])}) provably finish as early as their courses allow: {n(f['earliest_by_units'])} because the units alone need that long, {n(f['earliest_proved_by_solver'])} proved by the solver. "
            f"{n(f['could_finish_a_quarter_sooner'])} could end a quarter sooner{undecided}. The check keeps each plan's courses, so other course choices are not ruled out. Run `python scripts/check_finish_dates.py` to repeat it.\n\n")


def schedule() -> str:
    s = j("schedule")
    f, q = s["filled_later_by_history"], sorted(s["published"])[0]
    return (f"For quarters UCSB has published, plans use the real schedule from the UCSB API instead of predictions: lecture times are checked for clashes and each class shows who teaches it. Full classes are flagged but stay in the plan, because the student may already be enrolled. Students can move one later or leave them all out. On {s['as_of']}, {qlabel(q)} listed {n(s['all_classes'][q])} classes, {n(s['published'][q])} of them undergraduate. Of those, {n(s['full_on_download_day'][q])} had no open lecture seats, and they held {pct(s['share_of_enrollment_in_full_classes'][q], 0)} of undergraduate enrollment. Every class on the schedule can be searched, entered as enrolled and counted.\n\n"
            f"Three years of enrollment show which courses tend to fill. Plans take those earlier when nothing more important decides. Courses that filled in earlier quarters were more likely to fill in {qlabel(s['tested_on'])}:\n\n"
            + table(["In earlier quarters", "Courses", f"Full in {qlabel(s['tested_on'])}"], [[lab, n(f[k]["courses"]), pct(f[k]["filled"], 0)] for k, lab in (("usually", "Full at least two thirds of the time"), ("sometimes", "Full sometimes"), ("never", "Never full"))])
            + f"\nFull means at least {pct(s['definition']['full_share_of_seats'], 0)} of lecture seats taken by the end of the quarter, so this does not show how fast a class filled. Refresh it with `python scripts/update_schedule.py`, which needs a UCSB API key.\n")


def instructors() -> str:
    r = j("instructor_grades")
    t, lim, pub = r["test"], r["limits"], r["published"]
    return (f"Course pages show how each instructor's average grades compare with other instructors of the same course, for {n(pub['pairs'])} instructor-course pairs with at least {lim['min_students']} students over {lim['min_quarters']} quarters. Names are listed alphabetically, not ranked.\n\n"
            f"Gaps from 2015 to 2021 were compared with the same pairs from 2022 onward ({n(t['pairs'])} pairs): correlation {t['correlation']:.2f} (95% CI {ci(t['correlation_ci95'], 2)}). The shrunk gap predicts later grades better than assuming no difference (mean squared error {t['mse_shrunk_gap']:.4f} vs {t['mse_no_difference']:.4f}, change {ci(t['mse_change_ci95'])}), and gaps of {t['same_direction']['min_gap']} or more kept their direction {pct(t['same_direction']['share'])} of the time. "
            f"The ranges were set to hold 80% of later gaps on 2010 to 2019 data but held {pct(t['range80_coverage'])} in the test, and the app says so. A gap reflects grading and who enrolls, not teaching quality.\n")


def planner() -> str:
    p = j("planner")
    c, pa, gm, bp = p["complete"], p["partial"], p["gpa_mode"], j("browser_planner")
    return (f"The Python planner behind the API covers major courses only. It uses critical-path scheduling over prerequisite trees, unit caps and predicted offerings. Every plan (no completed courses, {p['max_units_per_quarter']} units per quarter, {qlabel(p['start_quarter'])} start) is re-checked for prerequisite order, unit caps and requirement coverage.\n\n"
            + table(["Majors", "Count", "Valid plans", "% valid"], [
                ["Fully parsed requirements", str(c["majors"]), str(c["valid"]), f"{c['valid_pct']:.1f}%"],
                ["Partially parsed (parsed part only)", str(pa["majors"]), str(pa["valid"]), f"{pa['valid_pct']:.1f}%"]])
            + f"\nAn optional GPA mode picks the option with the highest forecast GPA. {gm['valid_in_gpa_mode']} of {gm['majors_compared']} fully parsed majors keep a valid plan; where they differ, forecast plan GPA rises by {gm['mean_expected_gpa_gain_where_different']:.3f} at {gm['mean_extra_units_where_different']:+.1f} units on average.\n\n"
            f"`site/engine.js` is a JavaScript port that the degree planner builds on. It gave identical plans in {n(bp['plans_identical'])} of {n(bp['plans_compared'])} test cases with random completed courses, start quarters, unit limits and goals (`scripts/check_browser_planner.py`). "
            f"The stricter sheet reader behind the degree planner is separate, so these counts are lower than the ones above.\n")


def schedule_risk() -> str:
    r = j("schedule_risk")
    c, t, pb = r["counts"], r["test"], r["test"]["paired_brier_diff_main_minus"]
    names = [("main", "**Simulator, recalibrated (shipped)**"), ("main_uncalibrated", "Simulator, uncalibrated"), ("history_rule_mc", "Simulator with the simple history rule"), ("training_base_rate", "Constant base rate"), ("static_plan", "Plan never slips")]
    rows = [[lab, f"{t[k]['brier']['value']:.3f} [{t[k]['brier']['ci95'][0]:.3f}, {t[k]['brier']['ci95'][1]:.3f}]", f"{t[k]['reliability']['ece']:.3f}", "-" if k == "main" else f"{pb[k]['value']:+.3f} {ci(pb[k]['ci95'])}"] for k, lab in names]
    hr = pb["history_rule_mc"]["ci95"]
    return (f"A Monte Carlo simulator samples which courses run, replans when one does not, and estimates the chance that a plan finishes late. Backtested on {n(c['eligible_pairs'])} replayed plans over {c['distinct_majors']} majors ({n(c['test_pairs'])} in the test period).\n\n"
            + table(["Forecast of a late finish", "Test Brier (95% CI)", "ECE", "Shipped minus this (95% CI)"], rows)
            + f"\nIt clearly beats a constant base rate{' but is tied with the simple history rule' if hr[0] < 0 < hr[1] else ''}, so it is labelled \"{r['label_plan_risk']}\". It covers course availability only, not a student's chance of graduating. The web app applies the same idea to full-degree plans; that version has not been backtested, and the app says so.\n")


def freshness() -> str:
    e = j("external_checks")
    lc, up = e["live_catalog"], e["ucsbplat"]
    return (f"On a fixed random sample of {e['sample_size']} courses, {lc['identical']} of {lc['n']} available live catalog pages had identical prerequisite text, and "
            f"{up['same_course_set']} of {up['n']} courses on the student site [UCSBPlat](https://ucsbplat.com) had the same prerequisite courses.\n")


def pipeline() -> str:
    p = j("pipeline")
    lab = [("catalog_stage", "Catalog"), ("grades_stage", "Grades"), ("api_stage", "UCSB API"), ("majors_stage", "Majors"), ("load_clean", "Load into Postgres"), ("prereq_parse", "Prerequisite parsing"),
           ("grade_stats", "Grade statistics"), ("offering_model", "Offering model"), ("gpa_forecast", "GPA forecast"), ("planner_eval", "Planner evaluation")]
    rows_out = {"catalog_stage": ("courses", "courses"), "grades_stage": ("rows_after_merge", "grade records"), "api_stage": ("section_rows", "sections"), "majors_stage": ("requirement_rows", "requirement rows"),
                "load_clean": ("rows_course_offerings", "course offerings"), "prereq_parse": ("strings", "strings"), "grade_stats": ("rows", "cells"), "offering_model": ("predictions", "predictions"), "gpa_forecast": ("forecasts", "forecasts")}
    rows = []
    for k, name in lab:
        if k not in p:
            continue
        f = rows_out.get(k)
        rows.append([name, f"{p[k]['runtime_s']:,.1f}", f"{n(p[k][f[0]])} {f[1]}" if f else f"{p[k]['complete']['majors'] + p[k]['partial']['majors']} majors"])
    return table(["Stage", "Runtime (s)", "Output"], rows) + "\nEach stage is idempotent and raw responses are cached, so reruns make no network calls. Timings are from a 2-core machine.\n"


def engineering() -> str:
    e = j("engineering_stats")
    lat, code = e["api_latency"], e["code"]
    rows = [["Python lines (package / scripts / tests)", " / ".join(n(code[k]["nonblank_lines"]) for k in ("python_package", "scripts", "tests"))],
            ["Automated tests", str(e["tests_collected"])],
            ["Database", f"{e['database']['size_mb']} MB, {e['database']['tables']} tables, {e['database']['views']} views"],
            ["Plan generation per major, median / p95", f"{e['planner_generate_ms']['median']} / {e['planner_generate_ms']['p95']} ms"]]
    for k, lab in [("course_search", "`GET /api/courses/search`"), ("course_detail", "`GET /api/courses/{id}`"), ("eligible", "`POST /api/eligible`"), ("plan_cs_bs", "`POST /api/plan` (full CS degree)")]:
        rows.append([f"{lab}, median / p95", f"{lat[k]['median_ms']} / {lat[k]['p95_ms']} ms"])
    return table(["Measure", "Value"], rows) + "\nLatencies are in-process on a 2-core machine with a warm cache and no network.\n"


def build(coverage: list[dict]) -> str:
    cov = table(["Measure", "Value"], [[r["measure"], r["value"]] for r in coverage])
    parts = [(ROOT / "docs/readme_head.md").read_text()]
    for title, body in [("Data coverage", cov), ("Prerequisite parsing", prereq()), ("Offering prediction", offering()), ("GPA forecasting", gpa()), ("Grade statistics", grades()), ("Instructor grade gaps", instructors()),
                        ("Full-degree planner", degree()), ("Published schedule and full classes", schedule()), ("Major-course planner", planner()), ("Schedule risk", schedule_risk()), ("Data check", freshness()), ("Pipeline", pipeline()), ("Engineering", engineering())]:
        parts.append(f"## {title}\n\n{body}")
    parts.append((ROOT / "docs/readme_tail.md").read_text())
    txt = "\n\n".join(x.strip("\n") for x in parts) + "\n"
    return txt.replace("{{RESULTS}}", results(coverage).strip("\n"))


if __name__ == "__main__":
    rows = load_coverage()
    (C.REPORTS / "coverage.json").write_text(json.dumps(rows, indent=1))
    (ROOT / "README.md").write_text(build(rows))
    print("README.md written")
