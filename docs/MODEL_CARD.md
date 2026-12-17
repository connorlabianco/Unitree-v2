# Model card

Intended users: UCSB students exploring course options. This is not an official source; confirm plans with the catalog and an advisor. Numbers come from `reports/`.

## Course-offering model (`unitree/models/offering.py`)

- **Task.** Probability that a course runs 1 to 12 quarters ahead. The planner treats 0.5 or higher as offered.
- **Data.** Daily Nexus grade records. A class with at least 5 letter-graded students counts as an offering.
- **Features.** 28: same-quarter history, recency and frequency, enrollment level and trend, course level, instructor activity, horizon and subject.
- **Training.** Gradient boosting, refit each year on past quarters only and calibrated on validation quarters. It ships because its validation log loss (0.2756) beats the best baseline (0.3526).
- **Test.** 1,065,605 predictions over 9,548 courses. Log loss 0.2812 vs 0.3425, difference [-0.063, -0.059]. Brier 0.0837, ECE 0.0104, ROC-AUC 0.895, PR-AUC 0.670.
- **What drives it.** Same quarter history matters most: removing it raises log loss by 0.0315.
- **Training budget.** Over 5 seeds, test log loss changed by +0.0003 [-0.0012, +0.0017] with all rows and -0.0002 [-0.0013, +0.0010] with all rows and larger trees.
- **Limits.** Small and pass/no-pass-only classes look unoffered. The top probability bin predicts 0.926 and 0.831 were observed. Test quarters were visible during feature development, so the score may be slightly optimistic. The model does not know future catalog or staffing decisions.

## GPA forecaster (`unitree/models/gpa.py`)

- **Task.** Enrollment-weighted mean GPA of a course in a future quarter, with 80% and 90% intervals.
- **Data.** 68,554 course-quarters over 9,365 courses.
- **Test.** One quarter ahead: MAE 0.1726 vs 0.1738 for a shrunk mean, difference [-0.0044, +0.0018]. Four quarters ahead: 0.1744 vs 0.1794, difference [-0.0087, -0.0015].
- **Intervals.** Coverage is 80.7% and 90.8% one quarter ahead.
- **Limits.** Course-level averages only; it says nothing certain about one student. At four quarters ahead, interval calibration uses some grade records later than the earliest test cutoff.

## Prerequisite parser (`unitree/prereq/rules.py`)

- **Task.** Free-text prerequisite to an AND/OR tree with minimum grade, concurrency and non-course conditions.
- **Test.** 89.0% exact tree match on 100 held-out strings (95% CI 82 to 95), edge precision 0.970, recall 0.955. On the development set: 93.3%.
- **Labels.** Written by an LLM that also assisted with the parser, and not human-verified. A second LLM agrees exactly on 96% of strings.
- **Limits.** Some grade phrases, cross-listed courses and unusual subject names are still misread. The LLM and hybrid parsers are not scored.

## Schedule-risk simulator (`unitree/planner/risk.py`)

- **Task.** Chance that a plan finishes late because courses do not run, with fragile courses and backups.
- **Backtest.** 1,688 replayed plans over 89 majors, 850 in the test period. Brier 0.133 vs 0.212 for a constant base rate and 0.144 for a simple history rule (difference [-0.029, +0.009]).
- **Limits.** Course availability only: no grades, waitlists or petitions, and not a chance of graduating. Only 8 overlapping test start quarters, with today's catalog applied to past quarters. It is labelled "simulation, not validated". The web app's version for full-degree plans (`site/degree.js`) has not been backtested.

## Instructor grade gaps (`scripts/instructor_grades.py`)

- **Task.** How an instructor's average grades in a course compare with the other instructors who taught it, after removing campus-wide grade drift.
- **Test.** Gaps from 2015 to 2021 against the same pairs from 2022 onward, 1,079 pairs: correlation 0.49 [+0.41, +0.56]. Change in mean squared error against assuming no gap: [-0.032, -0.013]. Ranges meant to hold 80% of later gaps held 67%.
- **Limits.** Small groups are left out. A gap reflects grading and who enrolls, not teaching quality, so the app sorts names alphabetically and does not rank them.
