# Project Status

Last verified: 2026-12-27 (UTC).

## Current phase

V1 — The AWS pilot is in progress. The budget and hourly ingest stacks reached
CREATE_COMPLETE. The first scheduled cloud batch passed. The analytics
stack needs a retry after a Scheduler date validation failure.

The eight handoff files were absent in the actual clean workspace at
fbceb27b3b2d6957fba814a1e2ea7c7e386d0399. The user explicitly authorized rebuilding
them. Existing committed code and historical raw files were retained.

## Verified progress

- EC2 launched the original `t4g.large` and verified the release archive.
  Scheduler rejected a first midnight more than five minutes in the past.
  CloudFormation initiated rollback of the analytics stack. The revised
  combined template enables the next cron occurrence without a past bound,
  retaining the exclusive end date. Collection runs in a separate stack.

- Initial deployment in us-east-1. CloudFormation created the account-wide
  $50 monthly budget before credits and tax. Actual thresholds are 50%, 80%
  and 100%, with a forecast threshold at 100%. Alerts do not cap spend.
  CloudShell initialization reported account verification pending. The
  CloudFormation console accepted the budget template independently.
- CloudWatch recorded the first automatic invocation on 2026-12-27 at
  22:42 UTC, with **47,004** items, 7,348.53 ms duration and 504 MB peak
  memory. Verified both the gzip object and its manifest in the private
  S3 hour prefix. AWS confirmed the current SNS email subscription.
  No alarm delivery test or long-running reliability claim is implied.
  The first attempt rolled back because Scheduler required millisecond
  precision. The active stack ends at 2027-01-28T02:10:00.000Z.
- Built and tested the [hourly Lambda template](infra/cs2-bronze.json)
  with S3 conditional writes, manifest recovery, duplicate protection and
  a persistent pause on HTTP 429. Refresh both templates with
  `python infra/build_bronze.py`. The deployment email is supplied privately.

- Selected a [07:00–19:00 analytics pilot](docs/AWS_COST_ESTIMATE.md)
  at UTC−07:00, with independent ingestion scheduled 24 hours a day.
  The offline timeline check counted 744 hourly slots and 372 host hours
  over 31 days. Expected low-traffic cost is $37.86–40.86 for 31 days
  before tax, credits and initial backfill. The 62-day estimate includes
  $91.72 at the high end with $5 per month reserved for variation.
- Added a [disabled EC2 schedule template](infra/ec2-hours.json) with an
  explicit trial interval and one existing host as its target. Checked
  resource property names and required fields against the us-east-1
  CloudFormation specification 275.0.0. That initial review was offline.
- Tested [local overnight catch-up](docs/LOCAL_INGESTION.md#overnight-catch-up)
  on one real payload in 12 simulated slots. Staged 2,820,240 rows in 66.22
  seconds. Rechecked and skipped 12 batches in 22.92 seconds. The separate
  real 21:00 UTC batch was also verified and skipped. No data was uploaded.
- Locally transformed the same verified snapshot 24 times in temporary
  directories. All output digests matched. Processing 5,640,480 rows took
  125.63 seconds across the calls. This only benchmarks local staging.
  Intermediate JSONL would reach 267.18 GB if retained for 62 days.

- All **104 offline tests passed** with `python -m unittest discover -s test -q`.
  Python compilation, Bash syntax checks and git diff checks also passed.
  Revalidated the existing real staging file and converted all 235,020 rows
  to PostgreSQL COPY input values, 47,004 per market. This was an offline check.
  Coverage includes transport/gzip, duplicate JSON keys, counts/types, UTC time
  provenance, idempotency, integrity, atomic failures, catalogs, exact amounts,
  schedule settings, gaps, late arrivals and recovery after corrupt input.
- Native Python HTTPS received HTTP 200 from OpenSkin health outside the sandbox.
  Sandboxed execution reproduced Windows error 10013. No dependencies installed
  and no TLS verification disabled.
- Final live Bronze: HTTP 200; **47,004** names; **7,834,470** gzip bytes.
  Source envelope: 2026-12-27T21:19:33.13558477Z; completed receipt:
  2026-12-27T21:25:25.491305+00:00. Stored/wire SHA-256:
  8ca9b34be47a1c057331dd43ca2e177138bd6acefb48c43ffb7b5a8843e357d9.
  Immediate repeat verified integrity and skipped without another API request.
- Full catalog: **95 pages**, limit 500, **47,004** unique names. Collected from
  2026-12-27T21:22:01.773331+00:00 to 2026-12-27T21:26:00.394849+00:00.
  Serial requests with two-second delays, no retries; saved hashes, pagination
  and flag summaries replayed successfully. Catalog/bulk name sets match exactly.
  No source snapshot token exists to guarantee point-in-time pagination.
- Source flags / name heuristics: StatTrak **5,096 / 5,097**;
  Souvenir **7,732 / 7,732**. Sole StatTrak mismatch: literal source name
  `StatTrak™ Music Kit |`, source flag false and type absent. Preserve the source
  record and flag it for review. Historical Souvenir discrepancy causation remains
  unproven because no complete historical catalog was saved.
- Both historical bulk snapshots replayed successfully: **38,043** items each.
  Repeat replay skipped. Unknown original observation times remain NULL.
- Final live batch produced **235,020** staging JSONL rows (47,004 x 5 markets),
  **179,557,552** bytes. Exact decimal monetary strings, missing/null/zero/negative
  states, timestamps and lineage retained. Repeat verified and skipped. This is
  local file preparation, not PostgreSQL loading; size requires retention planning.
- Defined [five-table model contract](docs/DATA_MODEL.md): batch/item/market
  observations, missing-state latest selection, corrections/late data, currencies
  and UTC hourly-sample daily metrics.
- Verified main and origin URL; fetched origin/main normally. Completion chat
  reports the actual commit and push outcome; successful push is not predeclared.

## Local evidence (Git ignored)

- Final schema-version-2 Bronze:
  data/raw/openskin/bronze_verified/prices/20261227T210000Z/.
- Initial version-1 live batch (request-start observation semantics; preserved):
  data/raw/openskin/bronze/prices/20261227T210000Z/.
- Full catalog and bulk_reconciliation.json:
  data/raw/openskin/catalog/catalog_20261227T212201773331Z_458bc4a3/.
- Historical replays: data/raw/openskin/bronze/replay/.
- Staging:
  data/staging/openskin/v1/87b9c4e05d0be193060b069b77e57a45084ae4f4f6e6b7e16d1bcd38c9460f0d/.

See [local ingestion report](docs/LOCAL_INGESTION.md). Raw and staging datasets
remain local and must not be uploaded to GitHub.

## Historical evidence

- Discovery on 2026-10-28 and count recheck on 2026-10-31 found **38,043** names;
  the original six offline tests passed. Original discovery code,
  [API report](docs/OPEN_SKIN_API_VALIDATION.md) and
  [JSON summary](docs/openskin_validation_summary.json) remain historical evidence.
- Original raw responses remain in data/raw/openskin/20261029T033914Z/ and
  data/raw/openskin/20261101T022436Z_count_recheck/.
- The 2026-10-30 revised proposal established PostgreSQL/Python/dbt/Airflow and
  SQL-grounded AI/RAG in V1. Estimates 84/36/38 hours are planning assumptions,
  not recorded work.

## Open issues and next task

- Deploy and verify the [private analytics host](infra/host/README.md).
  The release includes transactional loads, five business tables, dbt views
  and checks, hourly and replay DAGs, a read-only Streamlit dashboard and
  document retrieval. Database and host checks require AWS dependencies.
- Verify provider ask/bid/fees, timestamp meaning, currency coverage, per-market
  freshness and historical endpoint grain before authoritative publication.
  Collection success alone cannot make an old source quote fresh.
- Measure consecutive hourly captures and test actual boot, catch-up, graceful
  shutdown and failure notifications. Provider history is outside S3 replay.
- Test database size with indexes, bounded staging, backup growth, live query
  load, failure recovery and hourly catch-up. Price initial backfill and
  measure model usage. The $50 gross budget sends alerts. Obtain confirmation
  before adopting a configuration above the original $37.86–40.86 estimate
  for 31 days. The V1 pilot is authorized.
  Keep local dependencies unchanged. Install project dependencies only on AWS.

See [docs/ROADMAP.md](docs/ROADMAP.md). V2/V3 have not started.
