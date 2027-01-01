# Development Roadmap

Aligned with [project proposal.docx](project%20proposal.docx) on 2026-10-30.
All delivery components below remain planned unless explicitly checked off.
This roadmap does not authorize AWS deployment.

## V1 — Data Ingestion & Basic Query

- [x] Local OpenSkin current-price API discovery and validation.
- [x] Local Bronze collector with gzip, UTC lineage, hourly idempotency and replay.
- [x] Catalog pagination and source-flag reconciliation tools with offline tests.
- [x] Full live catalog acceptance and exact bulk name-set reconciliation.
- [x] Local exact-decimal JSONL staging preparation.
- [x] API metadata pagination, variant reconciliation, field mapping and
  approved listing-ask freshness rules.
- [x] Local Bronze collector and approved EventBridge/Lambda hourly collection
  into immutable S3 raw batches with UTC observation times and source lineage.
- [x] Historical API sample validation, batch checkpoints, bounded retries
  and isolated resume/replay.
- [x] Full-catalog 30-day import and reconciliation for Nov 29 to Dec 28, 2026.
- [x] PostgreSQL on EC2, temporary staging, five business tables, keys and indexes.
- [x] Python JSON validation, field conversion and batch loading into staging.
- [x] Incremental PostgreSQL publication, UTC daily samples and dbt serving checks.
- [x] Airflow hourly ETL and separate on-demand S3 replay DAG.
- [x] Streamlit item search, raw quotes, historical queries and read-only SQL tools.
- [x] Private document retrieval with separate SQL evidence.
- [x] Python/dbt data quality gates, market-specific freshness and CloudWatch alarms.
- [x] Verify failure notifications reach the intended SNS subscriber.
- [x] Validate listing-ask age thresholds and minimum comparison coverage.
- [x] Isolated latest-row protection, rollback and 30-day boundary tests.
- [x] Reconstruct a full live UTC day from S3 and reconcile daily statistics.
- [x] Review live retention eligibility and verify corrections and reconstruction in isolation.
- [x] Bounded SQL routing, documentation retrieval and simulated Bedrock tool selection.
- [x] Verify live project model tool selection against SQL and simulate budget exhaustion.
- [x] Verify a cited documentation explanation against a live eligible model.
- [x] Pilot integration, isolated failure/replay checks, authorized deployment
  and post-update scheduled collection through publication.

### Proposal effort breakdown

| Component | Estimated hours |
|---|---:|
| API Integration | 5 |
| Hourly Data Ingestion | 8 |
| Historical Backfill | 8 |
| Data Storage & Basic ETL | 8 |
| Python Data Loading | 7 |
| dbt Transformation | 10 |
| Airflow Orchestration | 8 |
| Data Quality & Monitoring | 7 |
| Basic Dashboard & SQL Tools | 6 |
| AI Agent & RAG Query | 11 |
| Testing & Deployment | 6 |
| **V1 total** | **84** |

### Pilot operating checks

1. Review the [acceptance evidence and operational limits](../STATUS.md).
   Maintain the metadata and quote field mappings.
2. Keep [query-time listing limits](FRESHNESS.md) distinct from execution
   prices and provider guarantees. Recheck thresholds if the cadence changes.
3. Use the approved daytime host for integration checks. Keep local Python unchanged.
4. Check overnight catch-up, duplicate replay, dbt gates and SQL results in the
   dashboard. Keep historical provider imports separate from snapshot recovery.
5. Recheck actual charges, disk growth and backup readiness before extending
   the pilot, changing host size or considering any live data removal.

Hourly collection must remain independent of long-running backfill/ETL.
S3 is the Bronze replay source; staging/core/marts are PostgreSQL schemas/models.
Glue, Athena and Parquet are no longer baseline deliverables in this proposal.

## V2 — Advanced Query & Historical Analytics

| Component | Scope | Estimated hours |
|---|---|---:|
| Historical Analytics | Price changes, moving averages, volatility and trends | 8 |
| Market Comparison | Cross-market spreads and price rankings | 6 |
| Dashboard Enhancement | History charts, filters, rankings and interaction | 8 |
| AI Agent Enhancement | MCP/tools, price thresholds and proactive notifications | 8 |
| Optimization & Testing | PostgreSQL indexes, queries, data validation and tests | 6 |
| **V2 total** | | **36** |

V2 acceptance covers the [metric definitions and session alerts](ANALYTICS.md)
and the [private MCP tools](MCP.md). Run the offline suite and the restricted
host checks in `test.host_rankings`, `test.host_analytics` and
`test.host_dashboard`. Deployment evidence is tracked in [STATUS.md](../STATUS.md).

- [x] Verify four opted-in questions with the live model, matching SQL
  evidence, correctly scoped explanations and citations.
- [x] Observe actual five-minute checks in a connected browser, including
  upward and downward price crossings, a negative control and deduplication.

The approved [paired daily refresh](V1_OPERATIONS.md#paired-rolling-daily-refresh)
is enabled on the existing scheduler. Its first scheduled publication passed
on Dec 30, 2026, including automatic resume, catalog reconciliation, all 950
checkpoints and both 30-day windows. See [acceptance evidence](../STATUS.md).

## V3 — Liquidity & Forecasting

| Component | Scope | Estimated hours |
|---|---|---:|
| Liquidity Analysis | Activity, bid/ask spreads and liquidity where supported | 6 |
| Anomaly Detection | Price anomalies, thresholds and statistical methods | 6 |
| Price Forecasting | Features and time-series models | 14 |
| Model Evaluation | Backtesting, MAE/RMSE and baseline comparison | 8 |
| Dashboard Integration | Predictions, anomalies and model performance | 4 |
| **V3 total** | | **38** |

The [V3 methodology and benchmark](V3.md) describe the two direct forecast
horizons, baseline, robust change flags, and volume and spread screens.
The private V3 release passed [host functional acceptance](../STATUS.md)
on 2026-12-30. Forecast accuracy beyond persistence remains an open research
question. The archived sample favored the baseline. The
[annual comparison](V3_YEAR_RESULTS.md) passed host functional acceptance
on Dec 31. It reports both horizon-specific errors and direction hit rates.

**Total planned effort: 158 hours** (84 + 36 + 38), not recorded time spent.

## V4 phase one — Event and price risk alerts

User-approved extension beyond the original effort estimate. See the
[monitoring contract](V4.md) and [acceptance status](../STATUS.md).

- [x] Valve notice ingestion, filtering, edition recognition and provenance.
- [x] Major tournament calendar with seven-day and one-day reminders.
- [x] Background six-hour and daily price checks across five markets.
- [x] Event scope, catalog examples and time-bounded associations.
- [x] Bilingual in-app risk center with evidence and item drilldown.
- [x] Verify restricted host performance, private UI and installed timer.

## V4.1 — Private watchlist and alert review

- [x] Persistent exact favorites with editable percentage, window, direction and cooldown.
- [x] Independent restricted watchlist comparisons and cross-market grouping.
- [x] Replay-safe alert history and daily UTC summary in both languages.
- [x] Validate against real market reads and the installed private dashboard.

External delivery is deferred. No email, Telegram, or paid model calls.

## V4.2 — Private operations

- [x] Quality, late-publication, Airflow and storage monitoring.
- [x] Bounded logical archives and isolated restoration checks.
- [x] Account billing snapshots, per-service amounts and independent schedule estimates.
- [x] Verify actual same-host recovery and installed private operations.

The [recovery evidence](../STATUS.md) covers logical database restoration
and private file checks. Whole-volume resilience remains outside this pilot.

## Monitoring acceptance targets

- Ingestion: API success, counts, S3 writes and last success; SNS email after
  90 minutes without a successful collection.
- Quality/publication: Python/dbt checks for valid values, nulls, duplicates,
  keys and completeness; isolate invalid data or block publication.
- Workflow/recovery: DAG/task state, durations, retries, final failure alerts,
  replay and backfill checkpoints.
- Freshness: source-level timestamps and per-market thresholds; track latest
  and aggregate model freshness independently of source health.
- PostgreSQL: storage/history growth, connections, latency and slow queries.
- Costs: AWS Budgets email at 50%, 80% and 100% of the chosen monthly budget.

AI price queries require read-only permissions, bounded/allowlisted SQL,
timeouts, row limits and answers grounded in actual query outputs.

Preserve all supported item names and variants. Do not analyze individual float or
paint seeds/patterns and do not implement automated trading.
