# Web app

`site/` is the live app: plain HTML, CSS and JavaScript on static JSON. It needs no server, database, keys or build step.

- **Planner**: up to three majors, courses taken, classes enrolled in now, start and graduation quarters. Enrolled classes are kept as facts, even when they are full or restricted, and the rest of the degree is planned around them. Transfer students can enter units and mark general education as done. Shows the whole degree as a prerequisite chart, a list or a requirement checklist. Each course can be marked as taken, refused, swapped, or moved to another quarter by dragging it or from its card. Classes can be added to any quarter by name, and each quarter can have its own unit limit. If the graduation quarter does not fit, the page explains why and offers changes that were tested. `engine.js` holds the prerequisite and offering logic, `degree.js` plans and checks the degree, and `worker.js` runs the risk simulation in the background. Everything a visitor enters stays in their browser.
- **Next courses**: every class on the schedule, searchable, for a major, for GE or overall. Classes with something to check, such as a missing prerequisite, are listed after the others with the reason. None are hidden.
- **Course explorer**: prerequisite tree, grades, instructor grade gaps, GPA forecast and offering probabilities.
- **Results**: measured numbers from `reports/`, each with its source file.

## Preview

    python -m http.server 8031 --directory site

## Publish

Upload the contents of `site/` to any static host, such as Cloudflare Pages.

UCSB's guidelines for student-developed applications ask for a notice that the app is not official (it is in the footer), open source code with a link, and hosting in the United States. UCSB's general terms restrict republishing site material. The app leaves out course descriptions, discussion sections and rooms. For published quarters it shows lecture times, lecturers and seat counts from the UCSB API. For past quarters it shows only how often a course filled. Grade comparisons use the public Daily Nexus records.

## Regenerate

Needs the Postgres database, current reports and Node.js:

    python scripts/export_static.py
    python scripts/check_browser_planner.py
    python scripts/check_degree_planner.py
    python scripts/check_finish_dates.py          # needs: pip install ortools
    pytest tests/test_static_site.py tests/test_degree_planner.py -q

## Refresh the schedule

Run this when a new schedule is published, and during registration if you want fresh seat counts. It needs a UCSB API key in `.env` ([setup](UCSB_API_KEY.md)) and takes 10 to 15 minutes the first time, then a couple of minutes.

    python scripts/update_schedule.py

To rebuild the file from responses already downloaded, without a key, add `--cached`. Then upload `site/` again. The key is only used on your computer and is not part of the site.
