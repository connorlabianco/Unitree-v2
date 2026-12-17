# Static demo site

`site/` is a read-only demo: plain HTML, CSS and JavaScript with precomputed JSON. It needs no server, database or build step, and works under any sub-path.

- **Planner**: a checked plan per major, for the fewest courses or the highest forecast GPA, with schedule risk.
- **Course explorer**: search, prerequisite tree, course-level grades, GPA forecast and offering probabilities.
- **Results**: measured numbers from `reports/`, each with its source file.

## Preview

    python -m http.server 8031 --directory site

## Publish

Copy `site/` to any static host, or use the included GitHub Pages workflow (`.github/workflows/pages.yml`): in the repository, set **Settings > Pages > Source** to **GitHub Actions**.

UCSB's guidelines for student-developed applications ask for a notice that the app is not official (it is in the footer), open source code with a link, and hosting in the United States. UCSB's general terms restrict republishing site material. The site leaves out course descriptions, sections, instructors, enrollment and rooms. To leave out prerequisite text as well, remove the `p` field in `scripts/export_static.py` and export again.

## Regenerate

Needs the Postgres database and current reports:

    python scripts/export_static.py
    pytest tests/test_static_site.py -q
