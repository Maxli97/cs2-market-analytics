# V1 operations and acceptance

## Paired rolling daily refresh

The existing Airflow scheduler runs `cs2_rolling_daily` at 15:15 UTC,
08:15 fixed UTC−07. The first scheduled run after deployment is Dec 30,
2026 at 15:15 UTC and targets Dec 29. The task uses the UTC interval end
minus one calendar day, including when retried. The independent hourly
ingestion, morning catch-up and scheduled EC2 hours are unchanged.

Apply `warehouse/rolling.sql` as the loader after both original daily
snapshots exist. Install the worker, publisher, readers and callback
before the DAG. The first publication merges with the original snapshots.
Subsequent publications retain a rolling 30-date display and immutable
daily checkpoints. Each run normally covers three dates, or more after a
missed run. Target dates already published are skipped.

At 47,004 variants the worker requests 95 pages for each market and source,
950 requests before retries. Both endpoints share one catalog, pause and
advisory lock. Requests are serial with two seconds between batches.
Only daily summaries, provenance and request scope are persisted. Monitor
disk use, revision dates and missing end dates. A failed refresh keeps the
last published pair. A 429 records a shared pause in `provider.pause`.
Review rate limits before resuming. Do not clear a pause automatically.

To resume an approved incomplete target on the host, rerun that Airflow
task or use the loader's `python -B -m src.rolling_daily --target YYYY-MM-DD`
with the same UTC date. Do not trigger the manual native snapshot DAG for
routine refreshes. It does not advance the paired publication.

```sql
SELECT r.target, r.first_fetch, r.completed_at, count(b.run_id) AS saved,
       10 * ((cardinality(r.names) + 499) / 500) AS expected
FROM provider.roll_run r LEFT JOIN provider.roll_batch b ON b.run_id = r.id
GROUP BY r.id ORDER BY r.target DESC LIMIT 5;
```

## Independent daily summaries from historical hours

For an approved one-off import, use the existing validated catalog directory
and a separate, ignored local output directory. Fix both inclusive UTC dates
at the start of the run. Use the same arguments to resume. A new window or
correction needs a new directory. Run a single writer per output directory.

```text
python -B -m src.hourly_sample CATALOG FIRST LAST SAMPLE_DIR
python -B -m src.hourly_daily CATALOG FIRST LAST RUN_DIR --seed SAMPLE_DIR
python -B -m src.audit_hourly_daily CATALOG FIRST LAST RUN_DIR --by-date
python -B -m src.export_hourly_daily CATALOG FIRST LAST RUN_DIR OUTPUT.zip
```

The optional default sample takes the first 500 variants in SHA-256 name
order so the full run can reuse it as page zero. Skip both the sample and
`--seed` when no sample is needed. Each request covers one market, up to
500 variants and at most 30 closed dates. Requests are serial, separated by
at least two seconds after each network response. HTTP 429 stops the run
and records a pause for operator review. Do not bypass a rate-limit pause.
An interruption after receipt but before daily commit may require a refetch.

Only positive provider prices contribute to daily open, high, low, close,
sum and mean. The first and last valid UTC hour determine open and close.
Sparse days remain sparse. Nonpositive-only days carry counts and no price.
For a longer mean divide summed price totals by summed valid hour counts.
The native daily snapshot and the project's observed listing asks have
different definitions. This tool does not modify either one.

The final audit rechecks catalog membership, request identity, file hashes,
receipt times, daily counting and price consistency for all markets. It
cannot replay a discarded hourly response. The ZIP export repeats the audit
and checks the archive CRCs. Keep all data files outside Git.

## Provider daily snapshots

The [OpenSkin v1 pricing API](https://openskin.dev/) and the saved OpenAPI
contract distinguish Steam bids and asks, Skinport lowest listings, CSFloat
highest buy orders and the original CNY quotes for Buff163 and YouPin.
The pipeline retains native amounts and source timestamps. Fees, net proceeds,
execution prices and source expiry guarantees cannot be inferred from these
fields. The v1 health endpoint reports source status and update times.
Individual quote age can differ considerably. Run `warehouse/freshness.sql`
to inspect coverage. The two-hour diagnostic uses the existing collection-age
window. It does not authorize setting source thresholds or ranking prices.

The on-demand `cs2_provider_daily` DAG takes a revision label and inclusive
UTC dates. It accepts up to 30 completed dates. An example configuration for
an approved run is

```json
{"label":"daily_20261228_v1","first":"2026-11-29","last":"2026-12-28"}
```

1. Check remaining host hours, storage and the provider's rate-limit guidance.
   For 47,004 names and five markets the plan has 475 requests and at most
   7,050,600 daily points. One 500-name page in each market returned 58,054
   points, 107 empty series and 519,694 compressed bytes. A linear estimate
   of roughly 49 MB of wire data excludes PostgreSQL, JSON and WAL overhead.
   Coverage and latency vary by page. Allow for retries and the host stop.
2. With approval, trigger once. The loader commits the catalog plan first,
   then writes each validated response and all of its item series in one
   transaction. Network calls are serial with a two-second minimum pause.
   Transient failures allow two retries with backoff. HTTP 429 saves a
   global pause. Review `provider.pause` and Retry-After before operator
   intervention. No automatic unpause or recurring provider traffic.
3. Resume an interrupted run with the same label and dates. Existing
   checkpoints skip network access. A changed date range requires a new
   label. Only a completed revision is visible in `marts.provider_daily`.
   Earlier revisions remain for audit. A new completed snapshot replaces
   the entire displayed window. Use a new revision for source corrections.
4. Reconcile counts and scope before reporting success. Missing days stay
   missing. Empty arrays are valid. An omitted item fails validation.
   Arrays store the exact provider price string, volume and rolling 24-hour
   volume in that order. The original wire bytes preserve source timestamps.

```sql
SELECT r.label, r.expected, r.completed_at, count(b.received_at) AS received,
       sum(b.points) AS points, sum(b.empty_count) AS empty_series,
       sum(octet_length(b.wire)) AS wire_bytes
FROM provider.run r JOIN provider.batch b ON b.run_id=r.id
GROUP BY r.id ORDER BY r.id DESC LIMIT 5;

SELECT revision, market_code, count(*) AS series,
       count(*) FILTER (WHERE samples='{}'::jsonb) AS empty_series
FROM marts.provider_daily GROUP BY revision,market_code;
```

After publication run `python -m src.audit_provider daily_20261228_v1`
as the loader from the project root with the matching label and database.
It takes a read-only snapshot and checks the request plan, raw hashes,
counts, item identities and each stored date, price and volume. Any new or
removed catalog names since planning are reported separately. No API calls
are needed. Confirm the dashboard view exposes the same revision separately.

The dashboard role reads the serving view only. In the research tab, latest
quotes, observed daily statistics and OpenSkin history are separate tools.
In **Research assistant**, anyone who can reach the dashboard can use local
SQL and document search immediately. Choose **Request AI access** only for
model use. After the owner approves this tab, click **Check AI approval**
and select **Use the project AI for this question**. Opting in uses one OpenAI
tool-selection call and, if documentation matches, up to one explanation
call. A failed selection falls back to local rules without a second call.
The [project allowance](../infra/host/README.md#project-inference) applies
across all AI-approved sessions. Losing access keeps local queries available.
SQL evidence remains separate from generated
explanations. The application does not auto-renew a grant or switch models.

For an authorized live citation check run `python -m dashboard.smoke --citations`
as the dashboard user in the project root. This uses one model request only
after the policy passages are found. Compare the printed explanation with
[the policy](FRESHNESS.md). Check Steam at 7 hours, Skinport at 70 minutes,
receipt at two hours, and at least two eligible markets. A matching source
path alone cannot establish factual accuracy.

## Daily integrity and retention

Run the following as the loader from the application root, with the loader
environment already set. It reads one complete UTC day. No apply flag is
needed for verification.

```bash
/opt/cs2/venv/bin/python -m src.retention 2026-12-28
```

The audit regenerates each stage from S3 one hour at a time. It checks raw
and row digests, receipt times, slot identities and dbt publication marks.
Under the publication lock it checks the ledger again and compares actual
row counts, daily sample classes, sums, extrema, first and last valid asks
and timing. The latest-state foreign key protects pinned observations.
Partial or already compacted days fail closed. Unknown times remain untouched.

The optional reviewed-day operation is deliberately unscheduled. Before any
live use, obtain explicit removal approval, check for open corrections, verify
backups and review the dry run. Never bypass published ledger checks to
restore history into live aggregates. Corrections needing an older day must
be reconstructed separately and reconciled before any replacement.

Run `python -m test.host_retention` only in an isolated, empty ingestion
database named with the `cs2_accept_` prefix. The test uses synthetic source
objects and rollback transactions. Production data is unnecessary.

Run `python -m test.host_corrections` as the loader in an isolated
`cs2_accept_` database with unused synthetic slots on Jan 1–2, 2018. The
test rejects conflicting replay, checks out-of-order arrival and same-time
corrections, reconstructs a compacted day and rolls back the transaction.
Identity sequences can advance. No production database is eligible.

## Failure signals

The collector can repeat a transient GET once in the same slot. A rate limit
still pauses collection. The hourly sync reports exit code 3 for missing
interior hours or remaining work. The wrapper tests valid publications first,
then reports an incomplete range. Hourly reconciliation and saved-range replay
retry once after five minutes. The provider worker has a separate bounded
retry policy. A final task failure invokes the host failure metric for all
three DAGs. Standalone ETL still reports a failed invocation directly.

After a scheduled build, `warehouse/check_publication.sql` checks the newest
live receipt, daily statistics and existence of an eligible ask. No such check
runs while the host is intentionally offline. This check requires a running
scheduler. A trailing collection outage is covered by the separate
90-minute missing-publication alarm. Check Airflow import errors, task logs,
`ops.ingestion_batch.tested_at`, CloudWatch alarm history and SNS subscription
status independently. An alarm in OK state does not prove email delivery.
