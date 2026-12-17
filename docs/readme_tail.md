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
- Some majors use free-text or open-ended requirements and are only partly parsed. The API reports which requirements were skipped.
- Class standing, consent and major restrictions are shown but not checked. Courses with no history are assumed to run when a plan needs them, and the plan says so.
- The live web app predicts offerings for every quarter and does not use UCSB's published schedule.
- The plan checker shares helper functions with the planner and is not UCSB's degree audit.

## Data sources and terms

- **UCSB Academic Curriculums API**: used with a personal key that is never committed. Raw API responses are not published.
- **Daily Nexus grade data** ([grades-data](https://github.com/dailynexusdata/grades-data)): only derived statistics are published, with small cells hidden.
- **UCSB General Catalog**: course titles, units, prerequisite text and program requirements. Course descriptions are not published.

This is a student project, not an official UCSB application. Confirm plans with an academic advisor.

## Credits

UniTree v2 builds on the original [UniTree](https://github.com/connorlabianco/UniTree) by its team, which the name, look and idea come from. Data comes from UCSB and the Daily Nexus.
