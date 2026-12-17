# Web app

`site/` is the live app: plain HTML, CSS and JavaScript on static JSON. It needs no server, database, keys or build step.

- **Planner**: up to three majors, courses taken, start and graduation quarters. Shows the whole degree as a prerequisite chart, a list or a requirement checklist. Each course can be marked as taken, refused or swapped. `engine.js` holds the prerequisite and offering logic, `degree.js` plans and checks the degree, and `worker.js` runs the risk simulation in the background. Everything a visitor enters stays in their browser.
- **Next courses**: what the student can take next quarter for a major, for GE or overall.
- **Course explorer**: prerequisite tree, grades, instructor grade gaps, GPA forecast and offering probabilities.
- **Results**: measured numbers from `reports/`, each with its source file.

## Preview

    python -m http.server 8031 --directory site

## Publish

Upload the contents of `site/` to any static host, such as Cloudflare Pages.

UCSB's guidelines for student-developed applications ask for a notice that the app is not official (it is in the footer), open source code with a link, and hosting in the United States. UCSB's general terms restrict republishing site material. The app leaves out course descriptions, sections, enrollment and rooms. Instructor names come from the public Daily Nexus grade records, not from UCSB's API.

## Regenerate

Needs the Postgres database, current reports and Node.js:

    python scripts/export_static.py
    python scripts/check_browser_planner.py
    python scripts/check_degree_planner.py
    pytest tests/test_static_site.py tests/test_degree_planner.py -q
