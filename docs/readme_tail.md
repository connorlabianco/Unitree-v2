## Run it

The web app needs no keys, database or build step:

```bash
python -m http.server 8031 --directory site    # http://localhost:8031
```

To rebuild the data, retrain the models and run the full app with Docker:

```bash
cp .env.example .env                                      # optional: add a UCSB API key
docker compose up -d db
docker compose run --rm app python -m unitree.pipeline    # build the data and train the models
docker compose up --build                                 # http://localhost:8000
```

Without Docker, use Python 3.11+ and a Postgres at `DATABASE_URL`: `pip install -r requirements-dev.txt`, `python -m unitree.pipeline`, then `uvicorn unitree.api.main:app`. Without a UCSB API key the pipeline uses grade records only. To run the checks: `ruff check . && pytest`.

| Endpoint | Purpose |
|---|---|
| `GET /api/courses/search` | Course search |
| `GET /api/courses/{id}` | Prerequisite tree, offering history and forecast, grades |
| `POST /api/eligible` | Courses you can take next |
| `GET /api/majors` | Supported majors |
| `POST /api/plan` | Quarter-by-quarter plan |
| `POST /api/plan/risk` | Schedule risk for a plan |

## Degree planner data

```bash
python -m unitree.etl.degrees              # requirement sheets and GE tags from the public catalog, no key
python scripts/instructor_grades.py        # instructor grade gaps from public grade records
python scripts/update_schedule.py          # published schedule and seat counts, needs a UCSB API key
python scripts/check_degree_planner.py     # re-check the planner
```

## Capacity analytics (local)

Build a validated dimensional warehouse and offline dashboard from existing published exports: `python -m analytics.refresh`. See [analytics architecture, KPI definitions, and Power BI handoff](docs/ANALYTICS.md). The optional PostgreSQL and Power BI integrations are separate from the production planner. For append-only daily captures and observation-to-observation changes, run `python -m analytics.history --refresh` and see [snapshot history](docs/HISTORY.md). Run `python -m analytics.collect` for local orchestration and verified, date-partitioned Parquet. See [local data engineering pipeline](docs/LAKE.md) for optional scheduling, PySpark and benchmarks.

## Repository layout

| Path | Contents |
|---|---|
| `unitree/` | Pipeline, parser, models, planner and API |
| `sql/` | Schema and analytics views |
| `scripts/` | Evaluations, experiments and document generators |
| `reports/` | Measured results as JSON |
| `data/` | Labelled prerequisite strings |
| `frontend/`, `site/` | Frontend for the API; the live web app |
| `docs/` | [Model card](docs/MODEL_CARD.md), [case study](docs/CASE_STUDY.md), [API key setup](docs/UCSB_API_KEY.md), [web app](docs/SITE.md) |

## Limitations

- Grade records only include classes with at least 5 letter-graded students, so small classes look unoffered. Coverage is also thinner in the most recent quarters.
- Prerequisite labels are LLM-written, not human-verified.
- Degree plans read 2026-27 requirement sheets from the catalog. Rules written as prose were transcribed by hand in `unitree/etl/degree_rules.py` and have not been checked by UCSB. Unit limits inside some elective lists are not enforced. The Python API reads only the structured part of each sheet and reports what it skipped.
- Class standing and consent are shown but not checked. The degree planner avoids general education and elective courses that are closed to the student's major. It assumes the Entry Level Writing requirement is met. Courses with no history are assumed to run when a plan needs them, and the plan says so.
- Seat counts are from the day the schedule was downloaded. Only lecture times are checked for clashes, not discussion sections. Quarters that are not published yet use predictions.
- The plan checker shares helper functions with the planner and is not UCSB's degree audit.

## Data sources and terms

- **UCSB Academic Curriculums API**: used with a personal key that is never committed. Raw API responses are not published.
- **Daily Nexus grade data** ([grades-data](https://github.com/dailynexusdata/grades-data)): only derived statistics are published, with small cells hidden.
- **UCSB General Catalog**: course titles, units, prerequisite text and program requirements. Course descriptions are not published.

This is a student project, not an official UCSB application. Confirm plans with an academic advisor.

## Credits

UniTree v2 builds on the original [UniTree](https://github.com/connorlabianco/UniTree) by its team, which the name, look and idea come from. Data comes from UCSB and the Daily Nexus.
