# Frozen annual daily archive

This one-off archive covers 2025-12-30 through 2026-12-29 inclusive (UTC).
The dashboard can show the exact frozen year separately from its current
365-date window. The [V3 model](V3.md) fits on demand using the current
window. The archive import does not run predictions or modify the daily
refresh, hourly observations or raw S3 ingestion.

## Input and retention

The final 30 dates come from the verified paired revision ending 2026-12-29.
Initialization copies that revision's daily values and origin references in
a single transaction before the next live refresh can replace its serving
window. The same 47,004 exact item names are frozen for the whole archive.
Reordering the catalog does not change SHA-256 name ordering. Each of the
95 pages has at most 500 names.

For the earlier 335 dates, every page is queried for both history intervals
across Steam, Skinport, BUFF163, YouPin and CSFloat. The v1 public batch API
accepts explicit start and end dates. Its default range is not used.
The [request plan](../src/annual_history.py) uses longer windows for sparse
history and shorter windows for dense hourly segments. All calendar dates
are requested even if a probe reported nothing.

- `hourly` identifies the source interval. Stored values are **daily**
  open/high/low/close, valid sum, mean and hour counts. Only positive hourly
  prices enter these calculations. One valid hour yields a flat candle.
- `daily` identifies native daily arrays with exact price text, source
  volume and rolling volume in separate fields. Only documented Steam
  daily volume is used as traded units.
- Arbitrary price correction, filling missing dates with zero and replacing
  one series from the other are prohibited. An empty response series is
  retained as an empty map. A missing requested item is a validation error.
- Hourly HTTP bodies live only in worker memory. The recorded digest
  identifies the source response at receipt. A later audit cannot recreate
  an hourly response that was never retained.

## Operations

The manual `cs2_annual_history` DAG has no recurring schedule. It invokes
the existing loader environment in bounded slices. Only one provider worker
may run at a time. The annual worker runs within the existing daytime host
window, leaves the regular morning sync alone and reschedules between
slices. A different catalog or date range requires a new reviewed plan.

Each successful response is committed with its covered dates, request
identity, receipt time, source and daily digests, item count and day counts.
Resume reuses validated checkpoints. Delays and bounded transport retries
are separate from DAG rescheduling. HTTP 429 sets the shared pause. Review
Retry-After and any budget or disk guard before authorizing further work.
Never reset a pause or increase provisioned resources as part of recovery.

Use the following operational checks as the loader. Keep account and
billing details out of version control.

```sql
SELECT r.label, r.planned, count(b.ordinal) AS saved, r.attempts,
       sum(b.wire_bytes) AS response_bytes, max(b.received_at) AS last_receipt,
       r.finished_at, r.audit->'totals' AS verified_totals
FROM provider.annual_run r
LEFT JOIN provider.annual_batch b ON b.run_id=r.id
GROUP BY r.id ORDER BY r.id DESC LIMIT 1;

SELECT market_code, kind, count(*), count(DISTINCT request_id),
       sum(n_days), sum(n_valid), sum(n_hours)
FROM provider.annual_batch GROUP BY market_code, kind ORDER BY 1,2;
```

The first query's totals include the seed after verification. The second
query describes only newly requested slices. The worker checks available
space, archive relation size and request attempts. No extra runtime,
volume expansion, model invocation or paid subscription is required.

## Acceptance

The [audit](../src/audit_annual.py) independently re-reads checkpoints
and stored sample maps, regenerates request identities, checks bounds,
checks native fields, verifies daily arithmetic and counts valid coverage by
market, date and type. It verifies seed provenance against retained source
references. The reader view `marts.annual_daily` remains empty until the
verification and publication transaction commits.

The annual view uses the exact market name, market code, kind and a bounded
set of non-overlapping slices. For each stored day, read the dated
`lineage` entry where present. Otherwise use the slice's receipt fields.
A complete set of requests is not evidence that all marketplaces supplied
365 observations for each variant. Check missing dates and per-candle hour
counts before using an annual series.

## Verified publication

The manual run completed on 2026-12-31 at 01:44 UTC. See [STATUS.md](../STATUS.md)
for coverage and reconciliation results. The label is
`daily_20251230_20261229_v1`. The following example is for a restricted
reader connection with the project's publication and timeout checks.
Bind the original market name and a supported market code as parameters.

```sql
SELECT kind, first_day, last_day, samples, request_id, wire_sha256,
       received_at, daily_sha256, lineage
FROM marts.annual_daily
WHERE label = 'daily_20251230_20261229_v1'
  AND market_hash_name = %s AND market_code = %s
ORDER BY kind, first_day LIMIT 8;
```

At most seven slices exist per market and variant under this plan. To
inspect market-level coverage without scanning all sample values, the
loader can read the audit summary.

```sql
SELECT m.key AS market, k.key AS source,
       k.value->>'first' AS first_date, k.value->>'last' AS last_date,
       k.value->>'distinct_dates' AS dates_reported,
       k.value->>'reported' AS item_days, k.value->>'positive' AS valid_item_days
FROM provider.annual_run r
CROSS JOIN LATERAL jsonb_each(r.audit->'markets') m
CROSS JOIN LATERAL jsonb_each(m.value) k
WHERE r.label = 'daily_20251230_20261229_v1' AND r.finished_at IS NOT NULL
ORDER BY 1,2 LIMIT 10;
```
