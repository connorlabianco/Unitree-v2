# UCSB API key (optional)

The demo site and the tests need no key. A key is only used when you rebuild the data, to add class schedules from the UCSB Academic Curriculums API. Without one, the pipeline uses grade records only.

1. Log in at <https://developer.ucsb.edu>, open **Apps** and choose **Add app**.
2. Under **Academics**, tick **Academic Curriculums**, then save.
3. Open the app and copy its **Consumer Key**. The Consumer Secret is not used.
4. Run `cp .env.example .env` and paste the key after `UCSB_API_KEY=` in `.env`.

`.env` is gitignored and loaded automatically. Never put a key in the code or in `.env.example`.
