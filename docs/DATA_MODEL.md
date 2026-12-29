# V1 PostgreSQL data model contract

This document defines the target contract for the five business
tables in the revised [proposal](project%20proposal.docx). It preserves the adopted
PostgreSQL staging/core/marts architecture. See the [actual DDL](../warehouse/init.sql),
[transactional loader](../src/load_openskin.py), [dbt project](../warehouse/dbt/)
and [verified status](../STATUS.md) for the current subset. Staging on the host
uses a transaction-local temporary table. The batch ledger stores `tested_at`
only after the serving checks succeed.

The local preparation step `python -m src.stage_openskin --batch <bronze_batch>`
now writes immutable `quotes.jsonl` plus an integrity manifest under
`data/staging/openskin/v1/<batch_id>/`. It verifies Bronze, parses decimal amounts
exactly and emits five market rows per item, including unavailable-market states.
Amounts are decimal strings so the PostgreSQL loader can create `numeric`
values without a binary-float round trip. Batch identity uses source URL, mode,
collection slot and wire digest, independent of local directory placement.
This step prepares files; it does not load PostgreSQL or compute latest/daily
models. Legacy Bronze schema 1 observations carry `legacy_request_start`
provenance rather than being relabeled as response-receipt timestamps.

The mapping below uses the locally verified bulk response described in
[OPEN_SKIN_API_VALIDATION.md](OPEN_SKIN_API_VALIDATION.md) and
[openskin_validation_summary.json](openskin_validation_summary.json). Those
measurements are historical evidence, not current marketplace values. New live
verification and catalog results belong in the ingestion report and STATUS.md.

## Scope and implementation defaults

- Item identity is the complete source name, preserving all supported wear,
  StatTrak, Souvenir and other named variants. Catalog `name` joins exactly to
  bulk `data` keys; the analytical column is `market_hash_name`. Do not normalize
  case, strip symbols or merge variants. Float and individual paint patterns
  remain outside analytical scope.
- History represents collected observations, including unavailable quotes. Its
  deduplication key is `(batch_id, item_id, market_id)`, not a price or source
  timestamp. Repeated observations of an unchanged quote remain useful evidence
  of collection coverage. The additional history volume is a deliberate cost;
  measure it before implementing retention or partitioning.
- `ask` is the primary comparison measure. Keep bid separately; Steam median,
  Skinport mean/median and CSFloat base price are distinct metrics and never
  substitutes for a missing ask. An observed ask is not an executed sale price.
- Daily metrics describe hourly observations in UTC. They are not transaction
  averages, volume-weighted prices or time-weighted prices.
- Preserve each value's source currency. The verified bulk responses provided
  USD market quotes and some additional CNY native quotes; do not infer that
  every future response uses USD. No project-side FX conversion is defined.

These defaults settle local modeling choices. Provider-specific meanings,
refresh guarantees and historical API semantics still require evidence before
their corresponding fields or endpoints are published as authoritative.

## Timestamp and lineage contract

| Field | Meaning |
|---|---|
| `observed_at` | UTC time at which the collector finished receiving a successful response; never the source quote's timestamp |
| `collection_hour` | UTC hour used for the live collector's idempotency slot; separate from exact `observed_at` |
| `source_updated_at` | The individual market object's `updated_at`, parsed as a timezone-aware instant |
| `source_updated_at_raw` | Original timestamp text, retaining source precision beyond PostgreSQL microseconds |
| `payload_updated_at_raw` | Bulk response's top-level timestamp; not a substitute for an individual quote timestamp |
| `loaded_at` | Database ingestion time, which does not change an observation's historical position |
| `batch_id` | Stable identity assigned to the immutable Bronze batch, including source/endpoint and live slot or replay identity |
| `raw_location` | Local Bronze path initially; S3 URI only after approved storage exists |
| `raw_sha256` | Digest of the committed stored raw artifact, with wire digest also retained when storage encoding differs |
| `transform_version` | Version of the field mapping that produced normalized rows |

An operational `ingestion_batch` record owns raw lineage and publication state;
history references it. Staging and operational records are outside the five
business-table count. Batch states must distinguish pending, validated,
published and failed. Do not advertise a batch as published before its history
and derived-model quality checks succeed.

Replay must not replace `observed_at` with replay or load time. For old artifacts
without trustworthy original collection metadata, keep `observed_at` unknown,
record replay time separately, and exclude them from observation-day aggregates
and the latest-observation selection. A supplied original observation timestamp
must retain its provenance. Source timestamps alone do not establish collection
time.

## Five business tables

### `core.dim_item`

Grain: one exact `market_hash_name`; primary key `item_id`, unique constraint on
`market_hash_name`. Use deterministic database equality for this identity rather
than case-insensitive comparison.

Columns include source name, catalog type, weapon, skin, exterior, rarity,
`is_stattrak`, `is_souvenir`, metadata batch identity and metadata observation
time. Catalog fields absent from a record remain NULL, not inferred defaults.
Store source flags as flags; preserve disagreements with name heuristics in the
catalog reconciliation report. Do not replace authoritative source metadata
with keyword classifications.

Permit a dimension placeholder for a bulk name missing from the current
catalog. Its classification fields stay NULL until catalog evidence exists.
Retain the price observation and report the join mismatch rather than dropping
the variant. A metadata refresh updates the current dimension, while immutable
catalog batches preserve earlier metadata for audit. A historical attribute
analysis would need an explicit as-of catalog join; this table is not an SCD2
history.

### `core.dim_market`

Grain: one market; primary key `market_id`, unique `market_code`. Initial codes
are `steam`, `skinport`, `buff`, `youpin`, `csfloat`.

Store display name, canonical source field mapping, expected refresh interval
when verified and configured freshness threshold when approved. Refresh interval
and freshness threshold are different concepts. Leave unverified thresholds
NULL and return `unknown` freshness; the proposal's refresh estimates alone do
not establish a service guarantee.

### `core.fact_price_history`

Grain: one item/market observation in one validated batch; unique
`(batch_id, item_id, market_id)` with foreign keys to dimensions and batch record.
Produce a row for each supported market for every item present in the batch,
including a status row for missing or null market data. This makes a later
unavailable quote visible without carrying an older positive ask forward.

Retain source ask, mapped bid, currency, optional native ask/bid/currency,
timestamp fields, source-object presence, per-field presence and value status,
and transform version. Store amounts as PostgreSQL `numeric`; parse monetary
JSON numbers with `Decimal` in the future loader rather than round-trip through
binary floats. Raw artifacts remain the source of exact original JSON tokens.
Do not choose a restrictive decimal scale before profiling actual precision.

| Source | Ask path | Bid path | Optional native amount path |
|---|---|---|---|
| Steam | `steam.ask` | `steam.bid` | Not verified |
| Skinport | `skinport.ask` | Not supplied by the verified bulk shape | Not verified |
| BUFF163 | `buff.ask` | `buff.bid` | `buff.native_currency.{ask,bid,code}` |
| YouPin | `youpin.ask` | `youpin.bid` | `youpin.native_currency.{ask,bid,code}` |
| CSFloat | `csfloat.ask` | `csfloat.highest_bid` | Not verified |

`lowest_ask` is a provider summary, not a sixth market fact. Nested pattern and
paint-seed structures remain raw only. Unknown fields must be preserved in
Bronze and surfaced as schema drift for review rather than silently mapped.

Represent `market_missing`, `market_null`, `field_missing`, `null`, `zero`,
`negative`, and `positive` distinctly. Finite numeric zero or negative source
values can remain in audited history with invalid-for-comparison status; they
are never converted into valid prices. Wrong types, booleans and non-finite
numbers fail the relevant normalization quality gate. Keep the raw batch and
failure evidence; do not publish a partially normalized batch by accident.
Skinport's absent bid is unavailable, not zero.

### `core.price_latest`

Grain and primary key: `(item_id, market_id)`. Reference the history observation
chosen by greatest trusted `observed_at`, with stable `batch_id` as a tie-breaker.
Do not rank by load time or use only greatest `source_updated_at`: a correction
can retain or decrease the source timestamp while arriving in a later observation.
Out-of-order loading of an older batch must not move this table backward.

Expose the latest observation's raw ask/bid, validity status, observation time,
source time, batch reference and freshness inputs. A latest missing/null/invalid
ask produces a NULL usable ask even if an older observation had a valid value.
An item absent from a later complete batch is retained with its earlier last-seen
time and flagged absent from the latest published batch; serving must not present
its previous quote as currently observed. A separate last-known-positive query
may be useful, but must label the result historical.

Compute freshness at query time using both source age and observation age. A
stored `is_fresh` boolean alone becomes wrong as time passes. Missing source
time, unknown threshold, future source time beyond the chosen clock tolerance,
or excessive age produce explicit unknown/stale/invalid state. The default
current-price query returns a usable comparison price only when the quote is
positive, currency is supported, source freshness is verified, collection
freshness is acceptable and the item is present in the current published batch.
The SQL tool must return status and timestamps alongside any displayed amount.

### `marts.agg_price_daily`

Grain and primary key: `(item_id, market_id, price_date)`, with `price_date`
derived from trusted UTC `observed_at`. The V1 comparison currency is USD only
when explicitly supplied by the source. Retain observations in other currencies
in history, flag the currency change and exclude them from USD daily measures;
do not combine currencies under the three-column daily key. A future
multi-currency mart would require a different grain.

For each eligible UTC collection hour, use its one successfully published live
observation. Explicit replays of the same batch add no sample. Unscheduled
manual/replay batches must not increase that hour's weight; select the canonical
live slot by batch lineage. Keep historical-API records separate until their
grain and sampling rules are verified.

Columns should include:

- `mean_observed_ask`, `min_observed_ask`, `max_observed_ask`: finite positive
  source USD asks, without filling missing values or source-freshness filtering.
  The mean is `sum(valid sampled asks) / valid_sample_count`.
- `first_observed_ask`, `last_observed_ask`: first/last eligible positive sampled
  ask ordered by trusted observation time, with their timestamps. These are
  observed values, not exchange open/close trades.
- `observed_sample_count`, `valid_sample_count`, `missing_sample_count`,
  `invalid_sample_count`, `fresh_sample_count`, `unknown_freshness_sample_count`,
  and counts of expected, received and missing hourly collection slots.
- First/last observation time, source timestamp range, freshness-rule version
  and `computed_at`. An optional `mean_fresh_observed_ask` uses only samples
  passing the recorded freshness rules and has its own denominator.

No valid ask means NULL metrics and count zero. A day with no collected sample
has no price row; a query calendar may show its gap. Expected slots are bounded
by the configured collection start and end, so the first partial day is not
automatically called a 24-hour outage. Do not forward-fill overnight or bridge
collection gaps. Repeated observations of an unchanged source quote count as
repeated hourly observations, not new trades or source updates. Preserve that
distinction in metric descriptions.

## Replay, corrections and publication

1. Verify committed raw hash and manifest before loading. A batch identity with
   different bytes is an integrity conflict, never an upsert replacement.
2. Stage one batch with its transform version and validate row counts, source
   types, item/market keys, currency coverage and lineage. Count rows against the
   number of actual batch names and supported markets, not an old fixed catalog
   size.
3. Insert history with the unique observation key. A retry of identical content
   is a no-op; a conflicting normalized value under the same key fails visibly.
4. A later source correction is a new observation even when its source timestamp
   or price equals an earlier one. Preserve both versions. A late old batch is
   added to its original observation day and cannot displace a newer latest row.
5. Recompute latest candidates for affected item/market keys and daily rows for
   affected observation days. Incremental processing must include these keys and
   days explicitly; a `source_updated_at > watermark` filter alone loses late data.
6. Publish validated history and derived results atomically or behind a batch
   publication gate. Failed runs leave previously published results available;
   serving reads only published batches.

A transformation bug is a separate repair from a source correction. Preserve
Bronze, rebuild affected normalized rows under a new transform version in
staging, compare results, and replace the affected publication transactionally.
Do not fabricate a new source observation or silently ignore changed mappings.

## Planned constraints, indexes and acceptance checks

Use PK/FK and uniqueness constraints described above. Monetary positivity is a
condition for usable prices, not a constraint that destroys invalid raw evidence.
Use `timestamptz` for parsed instants and preserve raw timestamp text separately.
Candidate indexes are history `(item_id, market_id, observed_at DESC)`, history
`batch_id`, and daily `(price_date, market_id)`; confirm with actual query plans
and load sizes before adding more. Partitioning remains an evidence-based option.

Required future loader/dbt tests include exact-name preservation, catalog gaps,
NULL/zero/negative separation, CSFloat bid mapping, no invented currency,
timestamp precision/provenance, replay no-op, batch conflict failure, unchanged
hourly observations, same-timestamp source corrections, out-of-order loads,
latest missing quotes, removed catalog items, expired freshness, UTC day
boundaries, partial days, gaps, mixed currencies, and transactional recovery.
These are acceptance requirements, not a claim that database tests have run.

## Retention and reconstruction

Adopted on 2026-12-27. The [audit tool](../src/retention.py) defaults to
read-only reconstruction. The pilot currently keeps all loaded rows.

| Data | Retention | Purpose |
|---|---|---|
| `core.fact_price_history` | Rolling 30 days of hourly observations, with the exceptions below | Detailed trends and investigation |
| `marts.agg_price_daily` | Long term by item, market and UTC date | Coverage, valid USD ask sum and mean, minimum, maximum, first and last valid ask, and timing |
| `core.dim_item`, `core.dim_market`, `core.price_latest` | Keep identities and latest state | Search, variants, provenance and current observations |
| `ops.ingestion_batch` | Keep the ledger, digests, receipt times, S3 locations and check results | Audit, deduplication and recovery |
| S3 Bronze | Keep compressed snapshots and manifests long term, without automatic expiration | Restore older hourly evidence or recompute a day |
| Temporary staging | Release after each processing attempt | Bound peak disk usage |

Use the observation receipt time in UTC, never the upstream quote time,
to determine age. At daily maintenance consider only complete UTC days whose
end is at or before the run time minus 30 days. Preserve the boundary day.
Keep unknown-time records, unresolved corrections and rows referenced by
`core.price_latest` even if older. The current foreign key points to history.
Do not cascade a removal into the latest table.

Before implementing a cleanup job, prove that each affected day has valid
manifests and recoverable raw bytes. Reconcile published observations against
the ledger and daily valid, missing and invalid counts. Investigate missing
hours and failed dbt tests. Fail closed on incomplete evidence. Protect the
same write boundary as ordinary publication and test a dry run on a copy.

For an older hourly investigation, reconstruct into isolated staging. The
normal ingestion ledger skips already published batches. Bypassing the ledger
and adding samples again would double-count daily values. Rebuild an affected
day from its complete verified inputs for a correction, then atomically replace
that day's results after validation. Preserve the previous version for audit.

Expose daily granularity and coverage for older dates. Before enforcing this
policy, adapt the existing 31-day dashboard option to show the hourly cutoff
and label older daily data separately. Daily means are sample-weighted observed
USD asks. For a longer period divide the combined sum by the combined valid
count. Never average daily means without accounting for their sample sizes.
Daily statistics cannot reproduce the ordering of intraday prices, simultaneous
cross-market spreads, or bid histories.

## Provider history validation

The locally saved OpenAPI 1.0.0 document describes `POST /v1/history/batch`.
`src.openskin_history` plans deterministic batches of up to 500 exact item
names for one market, interval and inclusive date range. A 47,004-item
catalog needs 95 requests per market, or 475 for five markets, **per window**
if every market supports the requested interval. This is a planning count,
not a configured run. No network request is made by this module.

Validate the response scope, item set, empty arrays, UTC bucket uniqueness
and value types before accepting the batch. Retain the response digest with
the logical request ID to distinguish corrections from repeated processing.
Keep `history_price_usd` separate from live `ask`. A provider bucket has no
verified live receipt time. Keep rolling `volume_24h` separate from
per-bucket `volume`. Missing series cannot be replaced with invented zeros.
Daily sample requests passed for all five markets. See
[V1 operations](V1_OPERATIONS.md) for the separate provider schema, sparse
coverage and replay rules. Intraday provider intervals remain outside the
verified import. A provider price carries no guaranteed fee adjustment.

## Remaining evidence and configuration

Before authoritative database publication, verify source ask/bid definitions,
fees and unit conventions, timestamp meaning, supported currency codes and
per-market freshness thresholds. Finalize clock-skew tolerance, observation-age
limits and the collection start schedule. Historical API responses need their
own verified grain and correction contract before joining observation metrics.

The pilot uses psycopg 3 and a transaction for incremental updates before
dbt builds views and runs tests. Verify the hosted pipeline across restart,
late arrival, failed verification and replay. Document any deviations from
this contract before treating additional source fields as authoritative.
