# UCSB API key (optional)

The web app and the tests need no key. A key is only used on your computer, to download class schedules and seat counts from the UCSB Academic Curriculums API (`scripts/update_schedule.py`) or to rebuild the data. Without one, the pipeline uses grade records only and the site keeps its last schedule.

1. Log in at <https://developer.ucsb.edu>, open **Apps** and choose **Add app**.
2. Under **Academics**, tick **Academic Curriculums**, then save.
3. Open the app and copy its **Consumer Key**. The Consumer Secret is not used.
4. Run `cp .env.example .env` and paste the key after `UCSB_API_KEY=` in `.env`.

`.env` is gitignored and loaded automatically. Never put a key in the code or in `.env.example`.
