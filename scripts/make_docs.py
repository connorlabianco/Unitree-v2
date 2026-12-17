"""Generate docs/MODEL_CARD.md and docs/CASE_STUDY.md from reports/*.json. Run: python scripts/make_docs.py"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"


def j(name: str):
    return json.loads((ROOT / "reports" / f"{name}.json").read_text())


def n(x) -> str:
    return f"{int(x):,}"


def ci(a, d: int = 3) -> str:
    return f"[{a[0]:+.{d}f}, {a[1]:+.{d}f}]"


def model_card() -> str:
    o, g, pe, aa, sr, ms, ab = (j(k) for k in ("offering", "gpa_forecast", "prereq_eval", "annotator_agreement", "schedule_risk", "offering_multi_seed", "offering_ablation"))
    ig = j("instructor_grades")["test"]
    t = o["test"]["hist_gbm_cal"]
    bname = o["strongest_baseline_on_validation"]
    b, top = o["test"][bname], t["reliability"][-1]
    val = o["validation"]
    h1, h4 = g["horizons"]["1"], g["horizons"]["4"]
    dev = next(r for r in pe if "development" in r["split"])
    h3 = next(r for r in pe if "held-out 3" in r["split"])
    c3 = h3["ci95"]["exact_match_pct"]
    c, rt, pb = sr["counts"], sr["test"], sr["test"]["paired_brier_diff_main_minus"]
    worst = max((k for k in ab["variants"] if k != "full"), key=lambda k: ab["variants"][k]["log_loss_minus_full"]["diff"])
    d = {k: ms["comparisons"][f"{k} - shipped"]["test"] for k in ("uncapped", "uncapped_big_a")}
    return f"""# Model card

Intended users: UCSB students exploring course options. This is not an official source; confirm plans with the catalog and an advisor. Numbers come from `reports/`.

## Course-offering model (`unitree/models/offering.py`)

- **Task.** Probability that a course runs 1 to {max(o['horizons'])} quarters ahead. The planner treats 0.5 or higher as offered.
- **Data.** Daily Nexus grade records. A class with at least 5 letter-graded students counts as an offering.
- **Features.** 28: same-quarter history, recency and frequency, enrollment level and trend, course level, instructor activity, horizon and subject.
- **Training.** Gradient boosting, refit each year on past quarters only and calibrated on validation quarters. It ships because its validation log loss ({val['log_loss_calibrated_oof']['hist_gbm_cal']:.4f}) beats the best baseline ({val['baseline_log_loss'][val['strongest_baseline']]:.4f}).
- **Test.** {n(o['test_rows'])} predictions over {n(o['test_courses'])} courses. Log loss {t['log_loss']:.4f} vs {b['log_loss']:.4f}, difference {ci(o['log_loss_diff_model_minus_baseline_ci95'])}. Brier {t['brier']:.4f}, ECE {t['ece']:.4f}, ROC-AUC {t['auc']:.3f}, PR-AUC {t['pr_auc']:.3f}.
- **What drives it.** {worst.replace('drop_', '').replace('_', ' ').capitalize()} matters most: removing it raises log loss by {ab['variants'][worst]['log_loss_minus_full']['diff']:.4f}.
- **Training budget.** Over {len(ms['seeds_analysed'])} seeds, test log loss changed by {d['uncapped']['diff']:+.4f} {ci(d['uncapped']['ci95_across_seeds'], 4)} with all rows and {d['uncapped_big_a']['diff']:+.4f} {ci(d['uncapped_big_a']['ci95_across_seeds'], 4)} with all rows and larger trees.
- **Limits.** Small and pass/no-pass-only classes look unoffered. The top probability bin predicts {top['mean_p']:.3f} and {top['frac_pos']:.3f} were observed. Test quarters were visible during feature development, so the score may be slightly optimistic. The model does not know future catalog or staffing decisions.

## GPA forecaster (`unitree/models/gpa.py`)

- **Task.** Enrollment-weighted mean GPA of a course in a future quarter, with 80% and 90% intervals.
- **Data.** {n(g['n_course_quarters'])} course-quarters over {n(g['n_courses'])} courses.
- **Test.** One quarter ahead: MAE {h1['test']['model']['mae']:.4f} vs {h1['test']['shrunk']['mae']:.4f} for a shrunk mean, difference {ci(h1['model_minus_best_baseline_mae_ci95'], 4)}. Four quarters ahead: {h4['test']['model']['mae']:.4f} vs {h4['test']['shrunk']['mae']:.4f}, difference {ci(h4['model_minus_best_baseline_mae_ci95'], 4)}.
- **Intervals.** Coverage is {h1['interval_coverage_test']['80'] * 100:.1f}% and {h1['interval_coverage_test']['90'] * 100:.1f}% one quarter ahead.
- **Limits.** Course-level averages only; it says nothing certain about one student. At four quarters ahead, interval calibration uses some grade records later than the earliest test cutoff.

## Prerequisite parser (`unitree/prereq/rules.py`)

- **Task.** Free-text prerequisite to an AND/OR tree with minimum grade, concurrency and non-course conditions.
- **Test.** {h3['exact_match_pct']:.1f}% exact tree match on {h3['n']} held-out strings (95% CI {c3[0]:.0f} to {c3[1]:.0f}), edge precision {h3['rel_precision']:.3f}, recall {h3['rel_recall']:.3f}. On the development set: {dev['exact_match_pct']:.1f}%.
- **Labels.** Written by an LLM that also assisted with the parser, and not human-verified. A second LLM agrees exactly on {aa['annotator_exact_agreement_pct']:.0f}% of strings.
- **Limits.** Some grade phrases, cross-listed courses and unusual subject names are still misread. The LLM and hybrid parsers are not scored.

## Schedule-risk simulator (`unitree/planner/risk.py`)

- **Task.** Chance that a plan finishes late because courses do not run, with fragile courses and backups.
- **Backtest.** {n(c['eligible_pairs'])} replayed plans over {c['distinct_majors']} majors, {n(c['test_pairs'])} in the test period. Brier {rt['main']['brier']['value']:.3f} vs {rt['training_base_rate']['brier']['value']:.3f} for a constant base rate and {rt['history_rule_mc']['brier']['value']:.3f} for a simple history rule (difference {ci(pb['history_rule_mc']['ci95'])}).
- **Limits.** Course availability only: no grades, waitlists or petitions, and not a chance of graduating. Only {c['test_starts']} overlapping test start quarters, with today's catalog applied to past quarters. It is labelled "{sr['label_plan_risk']}". The web app's version for full-degree plans (`site/degree.js`) has not been backtested.

## Instructor grade gaps (`scripts/instructor_grades.py`)

- **Task.** How an instructor's average grades in a course compare with the other instructors who taught it, after removing campus-wide grade drift.
- **Test.** Gaps from 2015 to 2021 against the same pairs from 2022 onward, {n(ig['pairs'])} pairs: correlation {ig['correlation']:.2f} {ci(ig['correlation_ci95'], 2)}. Change in mean squared error against assuming no gap: {ci(ig['mse_change_ci95'])}. Ranges meant to hold 80% of later gaps held {100 * ig['range80_coverage']:.0f}%.
- **Limits.** Small groups are left out. A gap reflects grading and who enrolls, not teaching quality, so the app sorts names alphabetically and does not rank them.
"""


def case_study() -> str:
    o, p, pe, pl, dp = j("offering"), j("pipeline"), j("prereq_eval"), j("planner"), j("degree_planner")["groups"]
    lc = p["load_clean"]
    t, b = o["test"]["hist_gbm_cal"], o["test"][o["strongest_baseline_on_validation"]]
    h3 = next(r for r in pe if "held-out 3" in r["split"])
    c, pa = pl["complete"], pl["partial"]
    return f"""# Case study

## Problem

UCSB students plan around prerequisite chains, uncertain course offerings and unit caps. The original [UniTree](https://github.com/connorlabianco/UniTree) covered engineering courses with fixed JSON files and stored every prerequisite as a chain of ORs. UniTree v2 covers the whole catalog with a reproducible pipeline, real prerequisite trees, tested models and checked plans.

## Approach

1. **Pipeline.** Catalog, UCSB API, grade records and major requirements load into Postgres: {n(lc['rows_courses'])} courses, {n(lc['rows_grade_distributions'])} grade records and {n(lc['rows_sections'])} class sections.
2. **Prerequisite parser.** A rule-based parser builds AND/OR trees, with {h3['exact_match_pct']:.1f}% exact match on held-out strings.
3. **Offering model.** Calibrated gradient boosting with a time-based split: log loss {t['log_loss']:.3f} vs {b['log_loss']:.3f} for the best baseline.
4. **GPA forecast.** Gradient boosting with conformal intervals, used to choose among interchangeable courses.
5. **Planner.** The web app plans whole degrees from official requirement sheets: complete four-year plans for {dp['single']['complete']} of {dp['single']['plans']} full majors, and complete plans of any length for {n(dp['double']['complete'])} of {n(dp['double']['plans'])} random double majors, each confirmed by a separate checker. The earlier major-course planner in Python covers {c['valid']} of {c['majors']} fully parsed and {pa['valid']} of {pa['majors']} partially parsed majors.
6. **Schedule risk.** Monte Carlo simulation with replanning, backtested on past quarters.
7. **Service.** FastAPI, Docker, CI and a web app that runs the planner in the browser.

## Key decisions

- **Probabilities over labels.** The planner and simulator use probabilities, so the offering model is judged on log loss and calibration.
- **No test-set selection.** Models are chosen on validation quarters only; test intervals are reported as measured.
- **Baselines first.** Every model is compared with a simple rule. The GPA model ties a shrinkage formula one quarter ahead, and schedule risk ties a history rule; both are reported that way.
- **Course-level scope.** There are no student records, so nothing here predicts an individual's grades or graduation.
"""


if __name__ == "__main__":
    (DOCS / "MODEL_CARD.md").write_text(model_card())
    (DOCS / "CASE_STUDY.md").write_text(case_study())
    print("wrote docs/MODEL_CARD.md, docs/CASE_STUDY.md")
