# Web app

`site/` is the live app: plain HTML, CSS and JavaScript on static JSON. It needs no server, database, keys or build step.

- **Planner** and **Next courses**: pick a major and completed courses to get a quarter-by-quarter plan, what you can take next and schedule risk. `engine.js` runs the planner in the browser, and `worker.js` runs the simulation in the background. Completed courses stay in the visitor's browser.
- **Course explorer**: prerequisite tree, course-level grades, GPA forecast and offering probabilities.
- **Results**: measured numbers from `reports/`, each with its source file.

## Preview

    python -m http.server 8031 --directory site

## Publish

Upload the contents of `site/` to any static host, such as Cloudflare Pages.

UCSB's guidelines for student-developed applications ask for a notice that the app is not official (it is in the footer), open source code with a link, and hosting in the United States. UCSB's general terms restrict republishing site material. The app leaves out course descriptions, sections, instructors, enrollment and rooms.

## Regenerate

Needs the Postgres database, current reports and Node.js:

    python scripts/export_static.py
    python scripts/check_browser_planner.py
    pytest tests/test_static_site.py -q
