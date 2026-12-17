# Case study

## Problem

UCSB students plan around prerequisite chains, uncertain course offerings and unit caps. The original [UniTree](https://github.com/connorlabianco/UniTree) covered engineering courses with fixed JSON files and stored every prerequisite as a chain of ORs. UniTree v2 covers the whole catalog with a reproducible pipeline, real prerequisite trees, tested models and checked plans.

## Approach

1. **Pipeline.** Catalog, UCSB API, grade records and major requirements load into Postgres: 15,448 courses, 106,226 grade records and 70,720 class sections.
2. **Prerequisite parser.** A rule-based parser builds AND/OR trees, with 89.0% exact match on held-out strings.
3. **Offering model.** Calibrated gradient boosting with a time-based split: log loss 0.281 vs 0.342 for the best baseline.
4. **GPA forecast.** Gradient boosting with conformal intervals, used to choose among interchangeable courses.
5. **Planner.** The web app plans whole degrees from official requirement sheets: complete four-year plans for 113 of 113 full majors, and complete plans of any length for 1,000 of 1,000 random double majors, each confirmed by a separate checker. The earlier major-course planner in Python covers 29 of 35 fully parsed and 58 of 98 partially parsed majors.
6. **Schedule risk.** Monte Carlo simulation with replanning, backtested on past quarters.
7. **Service.** FastAPI, Docker, CI and a web app that runs the planner in the browser.

## Key decisions

- **Probabilities over labels.** The planner and simulator use probabilities, so the offering model is judged on log loss and calibration.
- **No test-set selection.** Models are chosen on validation quarters only; test intervals are reported as measured.
- **Baselines first.** Every model is compared with a simple rule. The GPA model ties a shrinkage formula one quarter ahead, and schedule risk ties a history rule; both are reported that way.
- **Course-level scope.** There are no student records, so nothing here predicts an individual's grades or graduation.
