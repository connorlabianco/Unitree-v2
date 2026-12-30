# UniTree Phase 4: cloud-hosted analytics, with an explicit $0 target

The operational pipeline can migrate to standard GitHub-hosted runners for
this public repository and a dedicated private R2 Standard bucket. The
existing Cloudflare site and Power BI project are unchanged until explicit
Worker version promotion. The public dashboard is staged at `/analytics/`
inside the existing static UniTree Worker. No separate Pages project is needed.
No code creates a bucket, creates a Worker, changes billing,
sets repository variables, issues credentials, or enables production.

## What runs remotely

1. GitHub Actions downloads the canonical immutable compressed captures
   from R2 and rebuilds the SQLite archive in its ephemeral workspace.
2. The optional live collector fetches only the next three published
   quarter candidates, reuses the existing historical fill summary and
   independently reconciles current capacity totals. It skips a capture
   already committed on the current UCSB campus date. Each quarter has a
   maximum of 80 base pages; the existing HTTP retry behavior may add
   requests. Prior still-future terms cannot silently disappear.
3. A separate Phase 1 build validates the local exports; the archive
   ingests the new actual capture. PyArrow writes per-date Parquet
   partitions. Spark SQL and ephemeral PostgreSQL reconcile the same
   source before cloud publishing.
4. Canonical gzip JSON capture objects and columnar Parquet are stored in
   private R2 under `unitree/v1/`. Conditional creation prevents overwrites.
   Restoring and comparing immutable payloads detects conflicts. The
   canonical capture commits first, then derived Parquet and metadata;
   an interrupted export can be repaired from the capture on replay.
5. A generated public dashboard exposes only date/term/subject
   aggregates for up to 180 recent captured dates with an 8 MiB payload
   limit. No raw API responses, instructor identifiers, times, keys,
   course-level records or SQLite files are published as analytics assets.

The cloud daily collector deliberately does **not** repeat the full
12-quarter historical refresh. `historical_fill_as_of` records the
separate date of the committed historical summary. Refresh that summary
through the existing authorized full updater periodically (e.g. quarter
rollover) and validate before committing updated site data. The cloud
public dashboard uses daily observed capacity only, not the old
historical aggregate. The lightweight collector does not alter the live
planner's schedule or publish raw API exports. No cloud job is required
to run on the laptop after migration.

## Cost controls (read before enabling)

- Use only the public repo's standard `ubuntu-latest` runner, not a larger
  runner or paid service. Standard public repository compute is free per
  [GitHub's billing documentation](https://docs.github.com/en/billing/concepts/product-billing/github-actions).
  The workflow does not persist paid artifacts/caches, times out after
  35 minutes and has one serialized run per day when enabled.
- Create a **dedicated, private, Standard-storage** R2 bucket named
  `unitree-analytics` only after checking your account-wide storage and
  operations headroom. The project's own guard limits the entire bucket
  to **1 GB and 3,000 objects**, checks planned writes first, caps
  individual objects at 4 MiB and refuses unknown object keys.
  A real initial capture's compressed canonical payload is about 52.9 KB,
  plus its approximately 27 KB Parquet object and small metadata file.
  Roughly 80 KB per similar capture is about 29 MB in 365 days.
  Actual sizes can grow. Free tier is account-wide, not per bucket;
  other projects may incur charges regardless of these safeguards.
  [R2 pricing](https://developers.cloudflare.com/r2/pricing/).
- The guard is a project-level policy, not an account-level billing hard
  cap. The user must verify remaining free storage and operation allowances
  and disable `UNITREE_R2_APPROVED` if usage nears them. Multiple writers
  are not supported; do not run manual seeding and the workflow in parallel.
  Do not publish raw responses or enable public access on the R2 bucket.
  No automated retention deletion: nearing the cap stops publishing.
- Opt-in schedule/production settings are repository **variables**;
  secrets are repository **secrets**. All variables default disabled
  when missing. Never expose credentials in screenshots, logs or Git.
  Public GitHub scheduled workflows are best effort and may be disabled
  after 60 days of inactivity. Check failures and re-enable if needed.
  [GitHub schedule documentation](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule).

## Safe deployment sequence

### A. Validate the code without any credentials

Commit the patch to your feature branch, open/merge your reviewed PR
into the default branch (after existing checks pass). The new workflow
appears under GitHub **Actions → UniTree cloud analytics**. Select
**Run workflow → validate** on the default branch. This mode makes no
API fetch, no R2 call and no Pages deployment. It builds the actual
checked-in source and runs the SQLite/PyArrow/Spark/PostgreSQL checks on
the hosted runner. Local optional smoke test:

```cmd
python -m unittest discover -s tests -p test_cloud.py -v
python -m analytics.cloud_job --mode validate --spark
```

### B. Prepare R2 without granting broad credentials

Only after checking the free allowance, create the private Standard R2
bucket `unitree-analytics` in the existing account. Do not enable
public r2.dev or a public custom domain. Create an Object Read & Write
S3 API credential limited to that one bucket; do not reuse another
program's key. Note its Account ID, Access Key ID and Secret Access Key.
Store these as GitHub repository secrets under **Settings → Secrets and
variables → Actions → Secrets**:

- `R2_ACCOUNT_ID`
- `R2_ACCESS_KEY_ID`
- `R2_SECRET_ACCESS_KEY`

Set the repository variable `UNITREE_R2_APPROVED=true` only when the
account-wide free-tier headroom has been reviewed.

If the initial laptop fetch finishes, seed that genuine archived history
before the first remote live collect. Verify it locally with
`python -m analytics.history --audit`, then:

```cmd
python -m pip install "boto3>=1.36,<2"
set "UNITREE_R2_APPROVED=true"
python -m analytics.cloud_store publish --prompt
set "UNITREE_R2_APPROVED="
```

The command prompts for the three R2 values without echoing or saving
them, restores any existing remote captures, and uploads only audited
canonical and Parquet objects. Do not run while the GitHub workflow is
active. If the local fetch hasn't finished or fails, choose **seed** in
GitHub Actions to initialize R2 from the verified December 17 source
without live API calls. No invented historical dates.

### C. Verify live cloud collection

Place the existing authorized, free UCSB Consumer Key in a GitHub Actions
secret named `UCSB_API_KEY`. Verify the authorization permits hosted
runner access and the planned frequency, and permits derived public aggregate publication. Set `UNITREE_LIVE_APPROVED=true`
only after confirming. Manually dispatch **collect** on the default branch.
Check the job log for actual capture date, lagged changes, Spark parity,
PostgreSQL sync and R2 object counts/bytes. Repeat the same day; it should
skip the fetch and immutable writes. Credentials must not appear in logs.

Do not set the schedule variable until this succeeds. Use `seed` to
repair missing Parquet objects after a failed write without calling UCSB.

### D. Add analytics to the existing UniTree Worker

The prepared deployment uses one existing asset-only Cloudflare Worker:
the original planner at `/` and analytics at `/analytics/`.
The workflow copies the checked-in static site into a disposable folder,
adds an Analytics link to its navigation, and copies in only the
validated aggregate dashboard. No canonical R2 object is public. The
existing website source remains unchanged; the generated bundle contains
both applications.

**Before granting a Workers token**, confirm the existing Worker name,
its public HTTPS root URL, and that it is an assets-only static website
with no custom server-side code or required runtime bindings. If there
are server-side bindings/functions, do not use this asset-only version
configuration until its full existing configuration has been reviewed.
Review the current deployment in Cloudflare and note the version ID for
rollback.

Then create an account-scoped Workers Scripts Edit API token for the
correct account. Store it as GitHub Actions secret
`UNITREE_WORKER_TOKEN`. Set repository variables:

- `UNITREE_WORKER_NAME`: exact existing Worker name, not a new Worker
- `UNITREE_SITE_URL`: existing site's HTTPS origin, no path
- `UNITREE_WORKER_APPROVED=true`: explicit authorization only after verifying the Worker configuration

The workflow compares existing live planner HTML, scripts, stylesheet
and key JSON assets against the repository's version (normalizing
Windows line endings). If anything differs, it stops before upload.
It does not prove every deployed asset is identical; review the live
site and the preview. If deploying updated planner code subsequently,
review the deployment separately rather than bypassing the mismatch
guard. The asset-only configuration specifies no routes, domain, main
script or triggers. Do not run trigger deployment. Existing public
routes are not intentionally changed. The configuration uses a fixed
compatibility date, which matters only if a script is later added.

Dispatch **preview** to restore R2, validate Spark and PostgreSQL,
assemble the site and upload a non-production version using
`wrangler versions upload`. No live API calls or R2 writes occur.
Review the version URL in the workflow log or Cloudflare Deployments
and test both planner navigation and `/analytics/` using the actual
preview. If version URLs are disabled, enable them only if appropriate
or inspect the uploaded version manually; do not promote untested code.

Copy the exact preview Worker version UUID into the **approved_version**
input and dispatch **production**. The workflow promotes that reviewed
version to 100% traffic; it does not create a different version for
production. The existing UniTree URL now hosts both views. Verify the
planner and analytics, and use Cloudflare's version rollback if needed.

[Workers static assets](https://developers.cloudflare.com/workers/static-assets/)
and [Worker versions and deployments](https://developers.cloudflare.com/workers/versions-and-deployments/)
describe the underlying hosting and preview mechanism.

### E. Enable unattended runs

Only after the manual cloud fetch and production dashboard are validated:
- Set `UNITREE_CLOUD_SCHEDULE=true` for one run per day at 15:17 UTC.
- Optionally set `UNITREE_AUTO_PUBLISH=true` to deploy the verified dashboard
  after each scheduled collection; Worker approval must also remain true.
  This automatically uploads and promotes the combined static Worker.
- To stop cloud ingestion, set both the schedule and live approval
  variables to false. To stop R2 calls, set R2 approval to false.
- Do not install a repeating Windows task. If already installed, disable
  it manually after cloud cutover.

## Validation scope

Local tests use a fake in-memory object store (no paid calls), synthetic
captures for conflict and recovery tests, and an offline real December 17
archive/build. They verify conditional-write intent, serialization /
restore / replay, storage guard, unchanged previous date, and aggregate
public output. The real R2 API, hosted runner, actual UCSB live fetch,
and Worker version deployment remain unverified until the manual stages above.
Spark and PostgreSQL were validated previously on Windows, and the
workflow repeats the same checks. No always-on hosted PostgreSQL server
or online Power BI service is provisioned; PostgreSQL runs inside the
ephemeral job. The site and history remain available with the laptop off.

## Historical quarter archive and dashboard

The daily snapshot archive is separate from historical academic-quarter
observations. Prior versions of the cloud dashboard published only the daily
capture dates. For the first historical import, use the existing full-fetch
cache on the laptop and its validated **live** warehouse build. Do not repeat
the upstream fetch, update the planner, or delete the cache.

The offline importer locates paginated cached responses using the original
API cache keys: the 12 earlier quarters are in `data/raw/ucsb_api/`, and the
then-current academic quarter is in `data/raw/ucsb_api/now/`. It refuses
missing, duplicated, or inconsistent pages, records the documented small
API-total shortfall, and independently reconstructs the existing historical
fill summary. Every course's observed quarters, full quarters, and rounded
median must exactly match the verified full-fetch warehouse. It retains
course ID, academic quarter, non-cancelled primary lecture count, reported
registrations and seats for all returned courses with primary lectures.
This is a **derived historical archive**, not a byte-for-byte backup of
the raw API JSON, and must not be described otherwise.

The date on this historical archive is the validated full-fetch build's
as-of date (older pages may have been cached earlier); it is not a claim
that all past data was measured on that date. The dashboard's historical
section displays eligible undergraduate course-quarters with at least 10
reported seats and >=95% fill as full, separately from the live snapshot
trend. It publishes only by-quarter/by-subject aggregates; no course IDs,
raw sections, student/instructor identities or credentials are added to
public analytics data. The historical view becomes visible after the private
historical object is imported.

On the laptop, after this code is merged and with no cloud writer running:

```cmd
python -m analytics.historical_quarters prepare
```

This is entirely offline, using the pointer at
`analytics/output/builds_live/latest.json` by default. A different valid
full-fetch build root can be specified with `--build-root`. The output
is `analytics/output/historical_quarters.json.gz`, which stays gitignored.
If validation fails, do not retry the upstream fetch or bypass validation.

Before uploading, verify that your academic API authorization permits
private derived archive retention and the chosen US hosting/data-residency
arrangement, and check account-wide free-tier headroom. Do not upload raw
API caches or student records. For historical storage only, run:

```cmd
set "UNITREE_R2_APPROVED=true"
set "UNITREE_HISTORICAL_APPROVED=true"
python -m analytics.historical_quarters publish
set "UNITREE_HISTORICAL_APPROVED="
set "UNITREE_R2_APPROVED="
```

The command privately prompts for the existing R2 credentials, verifies
that the historical build matches the corresponding immutable daily R2
capture, applies the shared 1 GB / 3,000 objects guard, writes one
immutable gzip JSON object and reads it back. Re-running with the same
payload verifies rather than overwrites it. Do not send secrets or raw
cache files to GitHub. The historical data is automatically restored on
subsequent cloud pipeline runs; no historical full refresh is scheduled.
Keep the raw local cache until you decide on an authorized raw backup;
this import does not replace it.

Then run `preview` in GitHub Actions on main, review the log for
`historical_as_of` and `historical_quarters`, and promote the new version
with its UUID. Verify both dashboard sections and retain the prior
deployed version for rollback. Manual live collection on a **new campus
date** is still required before enabling unattended cloud collection.
