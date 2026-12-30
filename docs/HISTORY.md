# Observed schedule history (phase 2)

The current capacity mart and existing Power BI report remain unchanged. This
separate append-only warehouse retains verified published schedule captures at
**snapshot date × course × published quarter** grain.

## Start and repeat

From the repository root, with the phase-one installation already in place:

```sh
python -m analytics.history --refresh
python -m analytics.history --audit
python -m analytics.history
```

The first command builds and reconciles the current local schedule exports, then
archives their actual source `as_of` date. It makes no network request. The second
checks database integrity, foreign keys and each stored payload checksum. The
third should report the same date as unchanged. The archive is
`analytics/output/history.sqlite` (gitignored). Back it up before deleting local
outputs. Use `--all-builds` to archive existing verified build directories.

For a genuinely new capture, run the existing `python scripts/update_schedule.py`
using your authorized UCSB API key (see [API key setup](UCSB_API_KEY.md)), then
run `python -m analytics.history --refresh` and audit again. The updater modifies
local public schedule exports and its independent report; history ingestion does
not publish them. Check the diff before committing anything. Never commit keys,
raw API responses, or local database files. A new capture requires an actual new
source date, not a new execution date. Same-day identical payloads are no-ops;
different payloads for the same date are rejected (daily grain). No date or
enrollment is fabricated when the schedule is unchanged or unavailable.

## Warehouse design

| Table or view | Grain or purpose |
| --- | --- |
| dim_capture | One row per actual published snapshot date, original build and source lineage, payload digest and row counts |
| dim_course_capture | Snapshot-specific offered-course attributes |
| dim_term_capture | Snapshot-specific published quarter |
| fact_capacity_capture | One course-term observation per snapshot. Composite keys prevent duplicates |
| v_daily_term_capacity | Snapshot and quarter KPIs |
| v_daily_subject_capacity | Snapshot, quarter, subject and level KPIs |
| v_course_observation_changes | Same course and quarter compared to the prior recorded observation |

An observation's change is not necessarily a day-over-day change: the prior
observation date is explicitly returned. Missing observations are not imputed
as zero. A course's first observation has null deltas. Weighted fill uses
enrollments with reported capacity divided by reported seats, not an average
of fill percentages. A zero denominator yields null. Registration counts are
not unique students. Do not sum enrollment or capacity across snapshot dates
and describe the result as current totals.

Historical fill summaries in phase one are a distinct dataset aggregated
across observed quarters; they cannot reconstruct daily historical observations.
The initial source is dated 2026-12-17 with 2,312 course-term observations.
That is one actual capture, not 2,312 days or a time series. Trend measurements
require subsequent real source dates.

## PostgreSQL

Start the same dedicated local PostgreSQL instance used in phase one. Run
(the example uses Windows CMD and the earlier local-only password):

```cmd
set "PGPASSWORD=local-dev-only"
python -m analytics.history_postgres --port 55432
python -m analytics.history_postgres --port 55432
```

The loader requires psycopg 3 (install with
`python -m pip install "psycopg[binary]>=3.1"` if needed), a loopback host and
the dedicated database `unitree_analytics`. It creates a separate schema,
`unitree_history`. No existing phase-one tables are replaced. It synchronizes
audited captures under a transaction/advisory lock, rejects incompatible
same-day payloads, and reconciles all stored dates against their archived
digests. The first run into an empty schema inserts one capture for the original
source; a replay inserts none. An existing target may contain additional older
captures not in the local archive: those are retained and audited, not deleted.

Example validation queries (in a PostgreSQL query client):

```sql
SELECT * FROM unitree_history.dim_capture ORDER BY snapshot_date;
SELECT * FROM unitree_history.v_daily_term_capacity ORDER BY snapshot_date, quarter_code;
SELECT * FROM unitree_history.v_course_observation_changes
WHERE previous_observed_date IS NOT NULL
ORDER BY snapshot_date, course_id, quarter_code;
```

With the December 17 source alone, the daily term view should show Winter 2027
with 2,312 offerings, 89,751 registrations, 153,577 seats, about 58.42% weighted
fill, 700 fully blocked offerings and 60,066 reported open seats. There are
zero comparable prior observations. Use the new schema for a future Power BI
history page, with an explicit snapshot-date slicer and separate trend measures.
The existing report does not need modification to keep working.

## Validation and operating limits

- Independently reconciled phase-one builds are required. The archive verifies
  build artifact hashes, source SQLite integrity, per-quarter reconciliation,
  row keys and dimensions, and payload checksums.
- Local SQLite capture ingestion is atomic per capture; batch ingest preflights
  input conflicts, then commits each capture separately. PostgreSQL sync is
  atomic as one transaction. Checksums detect accidental corruption, not
  malicious changes to both data and metadata; preserve trusted backups.
- Tests use synthetic multi-day examples only for logic validation; they never
  enter the real archive. CI tests phase-one parity and both loaders.
- This is a local, manual capture workflow, not an always-on job. Before
  scheduling collection, verify API terms and frequency limits, capture
  freshness, job secrets and backup retention.
- The next engineering milestone is partitioned columnar history and a measured
  batch-processing benchmark (separate synthetic workload, then real
  observations). Spark/Databricks and a real longitudinal BI page are not yet
  implemented or claimed.
