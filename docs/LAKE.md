# Local data engineering pipeline (phase 3)

**Cost constraint: $0.** Required components are local Python, SQLite and
open-source PyArrow. Local PySpark is optional. PostgreSQL is the existing
local container. No hosted cluster, paid orchestration, new Cloudflare
resources, trial, subscription or Databricks account is required.

## Architecture

```text
Published schedule + independent reconciliation report
  -> verified phase-one build
  -> immutable SQLite capture archive (date, course, published term)
  -> Hive-date-partitioned Parquet lake (Zstandard)
  -> PySpark SQL: term KPIs, subject KPIs, prior observation changes
  -> cross-engine reconciliation against SQLite
```

An optional local PostgreSQL sync remains separate; the old Power BI model
and deployed site do not change. Parquet is denormalized to the fact grain,
including subject, level and term label. The existing archive is canonical.
The data file omits the date column because Hive partition discovery supplies
it. A partition is staged, schema/row values verified against the archive,
checksummed, then renamed into place. Replay audits existing partitions and
never rewrites them. Each capture commits independently; restart is safe.
Audit work still scales with history length; this is not a constant-time
incremental scan or a Delta Lake transaction log.

## Install and run (Windows CMD)

From the repo root:

```cmd
python -m pip install "pyarrow==25.0.1"
python -m unittest discover -s tests -p test_lake.py -v
python -m analytics.collect
python -m analytics.collect
python -m analytics.benchmark_history
```

The collector makes **no API calls by default**. It preserves the source
snapshot date and emits a run record in `analytics/output/runs/`. The lake
is under `analytics/output/lake/snapshot_date=YYYY-MM-DD/`, with a single
`capacity.parquet` plus capture metadata per date. Output is gitignored.
If you have only the December 17 capture, the collector should show 2,312
rows and one partition. The first lake export inserts one partition; replay
inserts zero. The original archived date stays December 17 until new source
data is actually captured.

The optional existing PostgreSQL sync can be included in a local run:
```cmd
set "PGPASSWORD=local-dev-only"
python -m analytics.collect --postgres-port 55432
```

## Real live capture and scheduling (optional, opt-in)

Only proceed if you already have authorized UCSB API access that does not
cost you money, and verify usage terms/limits permit the chosen cadence.
Install the repository's existing updater dependencies if needed with
`python -m pip install -r requirements.txt`. Configure `UCSB_API_KEY` in
the existing gitignored `.env` as described in [API setup](UCSB_API_KEY.md).
Do not paste the key into logs or commit it. The collector calls the existing
updater with separate temporary schedule/report output paths, so tracked
site files are not modified. Cached raw responses stay under ignored
`data/raw/`; the existing updater refreshes its current-quarter cache.
The collector requires today's actual source date and independently
reconciles the build before inserting it. A successful date is skipped
on replay; failed fetches can be retried manually (API calls may occur again).
No collection occurs while the machine is off.

First run `python -m analytics.collect --fetch` manually if you have verified
the free authorization. An observed new date, not an execution timestamp,
is required for actual history. If authorization is missing, continue with
local no-network mode rather than buy API access.

Preview the Windows Task Scheduler task (PowerShell invoked from CMD):

```cmd
powershell -NoProfile -File analytics\schedule_local.ps1
```

After validating the manual live fetch and confirming the free API limits,
you can opt into a daily capture at 08:00 local time while logged in:

```cmd
powershell -NoProfile -File analytics\schedule_local.ps1 -Fetch -Install -At 08:00
```

Without `-Fetch` the installed task only archives the existing exports.
If PowerShell script execution is blocked, review the script and use a
session-scoped policy or run the collector manually; no system-wide policy
change is required. The installer will not overwrite an existing task.
Inspect/remove in Task Scheduler; no cloud scheduler is involved. The task
does not sync PostgreSQL (Docker may be stopped). Run records record status
and exception class, not secrets. Failed collection leaves a nonzero process
exit; a hung process is not automatically retried. A process crash may leave
`analytics/output/collect.lock`; remove only after confirming no collector is
running. Back up the canonical archive periodically.

## Optional local Spark

Install the free PySpark package into your Python environment and ensure a
compatible local JDK is installed. The suggested Spark 4.0 line uses Java
17 or 21 with `JAVA_HOME` set. Check `java -version` and `python --version` before proceeding. See the [Apache Spark installation documentation](https://spark.apache.org/docs/4.0.1/api/python/getting_started/install.html).
For Windows, local Java/Python configuration varies; do not download
untrusted winutils binaries. A compatible container/WSL environment is an
alternative if Windows Spark fails.

```cmd
python -m pip install "pyspark>=4.0,<4.1"
python -m analytics.spark_history
python -m unittest discover -s tests -p test_spark_history.py -v
python -m analytics.benchmark_history --spark
```

Spark runs with two local worker threads, no remote cluster. The validator
compares every result row, including previous-observation deltas, against the
SQLite implementation. On the initial capture there is no prior observation.
The synthetic multi-day test exercises missing dates, zero reported capacity
and term isolation. Validation collects results to the local driver; use
bounded samples/digests for very large production datasets. Spark code and
test were prepared here, but actual Spark runtime validation is pending.

The optional Databricks-source-format notebook
`analytics/notebooks/history_spark.py` reuses the Spark transformations.
It is a portable example, not a provisioned workspace. Do not sign up for a
paid service or upload data just to claim Databricks experience.

## Synthetic benchmark

`python -m analytics.benchmark_history` generates 60 artificial dates ×
2,312 artificial courses (138,720 rows). The benchmark uses a temporary,
separate lake and SQLite database, runs a warm-up followed by five timed
queries, checks identical counts and sums, and compares full-history scans
with date-pruned queries. Setup, write and initial checksum costs are not
included in the read timings; Spark startup is not included. Synthetic
data is never merged into the real archive. Results are in
`analytics/output/synthetic_benchmark.json`.

A measured development-machine run is in
`analytics/benchmarks/reference_synthetic.json`: SQLite 112.119 ms vs
PyArrow 83.820 ms on all dates, and SQLite 1.549 ms vs PyArrow 3.305 ms on a
single date (median of five; warm reads, this workload only). The date
predicate selected 1 of 60 Parquet partitions. SQLite was faster for the
indexed one-date query. These timings are hardware-dependent, do not prove
distributed scalability, and must not be represented as Spark or production
performance. The SQLite file contains fewer columns than Parquet, so file
sizes are reported only descriptively.
