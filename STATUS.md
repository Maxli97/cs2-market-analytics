# Project Status

Last verified: 2026-12-27 (UTC).

## Current phase

V1 — Local ingestion and staging preparation. Bronze collection, complete catalog
pagination, offline replay and JSONL staging are implemented and verified.
PostgreSQL, dbt, Airflow, cloud scheduling/storage, dashboard and AI serving are
not implemented. No AWS resources were created or deployed.

The eight handoff files were absent in the actual clean workspace at
fbceb27b3b2d6957fba814a1e2ea7c7e386d0399. The user explicitly authorized rebuilding
them. Existing committed code and historical raw files were retained.

## Verified progress

- Reviewed [V1 hosting costs](docs/AWS_COST_ESTIMATE.md) on 2026-12-27.
  Target 31 days of continuous operation and assess 62 days with additional
  credits. A single 8 GB Lightsail host with independent hourly ingestion
  projects to $47–50 per 31 days for low traffic, before tax and initial
  backfill. A $55 scenario includes a $5 reserve. The equivalent always-on
  EC2 candidate is more expensive. Capacity and recovery remain unverified.
  No AWS resources, budget notifications or account settings were changed.
- Locally transformed the same verified snapshot 24 times in temporary
  directories. All output digests matched. Processing 5,640,480 rows took
  125.63 seconds across the calls. This only benchmarks local staging.
  Intermediate JSONL would reach 267.18 GB if retained for 62 days.

- All **52 offline tests passed**: python -m unittest discover -s test -v.
  python -m compileall -q src test and git diff --check also completed.
  Coverage includes transport/gzip, duplicate JSON keys, counts/types, UTC time
  provenance, idempotency, integrity, atomic failures, catalogs and exact amounts.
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
  not recorded work. S3 Bronze/Lambda remain planned.

## Open issues and next task

- Implement SQL DDL, transactional Python staging loads and dbt checks from the
  model contract, followed by Airflow replay/backfill and bounded SQL serving.
- Environment checks found no psql/Docker/dbt/Airflow executable and no
  psycopg/psycopg2/dbt/airflow Python module. Current permission allows existing
  Python only, without installing dependencies. Database integration tests have
  not run; the next phase needs an approved prepared local environment.
- Verify provider ask/bid/fees, timestamp meaning, currency coverage, per-market
  freshness and historical endpoint grain before authoritative publication.
  Collection success alone cannot make an old source quote fresh.
- No hourly scheduler, sustained reliability/rate-limit benchmark, Lambda memory
  benchmark or historical API backfill has been verified.
- Test database size with indexes, bounded staging, backup growth, live query
  load, failure recovery and hourly catch-up. Price initial backfill and
  measure model usage. Use $50 before credits as the monthly review point.
  A modest overrun is acceptable for planning. Deployment remains paused.
  Do not incur paid costs or deploy AWS without approval.

See [docs/ROADMAP.md](docs/ROADMAP.md). V2/V3 have not started.
