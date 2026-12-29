# PostgreSQL 16 / dbt-postgres 1.9

Run `psql -v ON_ERROR_STOP=1 -d cs2 -f warehouse/init.sql -f warehouse/ask_policy.sql` as the database owner.
The file creates schemas and five business tables plus one operational batch
table, without users, passwords or external resources. Supply PGHOST, PGPORT,
PGDATABASE (default cs2), PGUSER and PGPASSWORD in the host environment. Install
psycopg 3 and dbt-postgres 1.9 only in the separately authorized AWS environment.

Use `python -m src.load_openskin --stage PATH` for each prepared staging directory.
Streamed COPY uses a transaction-local temp table, one batch at a time. No list
of all rows is retained in Python. A global transaction advisory lock serializes
loaders. Integrity/key/type failures roll back the entire batch. Batch hash
conflicts fail; published retries skip. Latest updates only affected keys and
daily aggregation adds each live schema-2 observation exactly once. No history
scan is needed to add a batch, including a late batch from an earlier UTC day.
Replay batches with unknown observation time cannot become latest or daily data.
Replay with supplied original time may inform latest, but does not add another
hourly sample to daily aggregates. Daily sums deliberately include stale source
quotes and expose counts; fresh-only statistics are not implemented.

Then run `dbt build --project-dir warehouse/dbt --profiles-dir warehouse/dbt`.
The loader owns transactional publication of the physical facts/latest/daily
tables through `publish.sql`; dbt owns serving transformations and business
tests. This avoids launching dbt against an uncommitted batch or scanning the
entire history for each catch-up hour. Failed dbt tests fail the orchestration
task. The five-table transaction itself remains published. The ETL wrapper
marks the tested batch range only after dbt succeeds. Dashboard tools check for
untested batches in a read-only repeatable-read transaction.

The loader role requires schema usage, SELECT/INSERT/UPDATE on ops/core/marts
tables, sequence usage, and TEMP on the database. The dbt role additionally needs
CREATE on marts and ownership of its own serving views. It needs SELECT on source
tables. The dashboard role requires only USAGE on core/marts/ops and SELECT on
the required tables/views; set `default_transaction_read_only=on`, statement and
idle transaction timeouts. Set passwords outside version control. Creating login
roles and applying exact grants is a deployment step, not part of init.sql.

Serving uses `marts.market_prices`: exact name, market_code, ask, bid, currency,
ask_state, bid_state, market_state, observed_at, source_updated_at,
source_updated_at_raw, batch_id, collection_hour, source_url,
source_freshness_seconds, present_in_latest_batch, freshness_status, usable_ask.
`usable_ask` stays NULL for unknown thresholds. The approved
[listing-ask rules](../docs/FRESHNESS.md) set `core.dim_market.freshness_seconds`.
The view also exposes `checked_at`, `eligible_until`, `trusted_receipt` and
`observation_freshness_seconds`.
Observation freshness defaults to 7200 seconds, clock tolerance is five minutes;
both are operational choices, not API guarantees. `marts.daily_prices` exposes
daily counts, decimal sum/mean/min/max and observed first/last values.

History joins `core.fact_price_history h` to `ops.ingestion_batch b` USING
`(batch_key)` and the dimensions; filter `b.status='published'`. Observation time
is stored once per batch, not repeated on every history row. Use the indexed
item/market key and a bounded observed-time range; never expose unrestricted SQL.
Source classification metadata remains NULL until a verified catalog sync loads
it; do not infer flags from item names.

Measure `pg_database_size`, table/index sizes, load duration and filesystem free
space before running an extended pilot. Full hourly observation history is large
even with shared batch lineage. No 62-day fit in 100 GB is claimed; daily
retention, partitioning and safe backup policy remain deployment acceptance
items. Staging JSONL is disposable only after a committed load and retained
Bronze permits replay; do not retain 62 days of staging on the host. This code
does not delete files or history automatically.
