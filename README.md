
# CS2 Multi-Market Price Analytics Platform

## Overview

A cloud-based data engineering platform designed to
collect, store, process, and analyze Counter-Strike 2
(CS2) marketplace data.

The project uses Python, the OpenSkin API, and AWS
services to build an automated data pipeline for
multi-market price comparison and historical analytics.

The platform collects market data hourly. Streamlit and the optional AI
assistant share bounded, read-only SQL tools over tested PostgreSQL data.
The private [V3 analysis panel](docs/V3.md) compares liquidity, flags
unusual price changes and evaluates experimental close forecasts.
The [V4 risk center](docs/V4.md) monitors Valve item updates, upcoming
tournaments, six-hour ask moves and daily closing-price anomalies.

This project is developed as a Data Engineering portfolio
project, with a focus on reliable data pipelines, cloud
architecture, data modeling, and analytical processing.

## Project Status

**V1 — Data Ingestion & Basic Query** passed pilot functional acceptance
on 2026-12-29.

The pilot reconciled 48 consecutive hourly snapshots across two overnight cycles.
[PostgreSQL and dbt](warehouse/README.md), the hourly and replay DAGs, read-only
Streamlit queries and local documentation retrieval passed pilot checks.
Anyone who can reach the dashboard can browse statistics and use local
queries without approval. Only [project AI](infra/host/README.md#project-inference)
requires a separate approval and opt-in.
Choose **简体中文** or **English** in the sidebar. Search by original market
name or a [CS2 game label](infra/host/README.md#building-simplified-chinese-display-names).
The service defaults to local queries. Bedrock remains disabled. See
[STATUS.md](STATUS.md) for verified deployments and remaining checks.

The [12-hour EC2 pilot](docs/AWS_COST_ESTIMATE.md) keeps hourly collection
independent of the 07:00–19:00 analytics window (UTC−07:00).
[Overnight catch-up](docs/LOCAL_INGESTION.md#overnight-catch-up) is tested
locally and on the host. The [host runbook](infra/host/README.md) describes catch-up,
validation and private dashboard access.

The target design was aligned with the revised
[project proposal](docs/project%20proposal.docx) on 2026-10-30.

## Feature Status

### V1 — Data Ingestion & Basic Query

- [x] OpenSkin API integration and query-time listing-ask limits
- [x] Hourly automated data collection
- [x] Historical import with per-batch checkpoints and bounded retries in isolation
- [x] Full-catalog provider snapshot acceptance across five markets and 30 UTC dates
- [x] Amazon S3 Bronze raw JSON storage and offline replay tests
- [x] PostgreSQL staging and five core business tables with keys and indexes
- [x] Python JSON validation, field mapping and batch loading
- [x] Transactional incremental updates, daily samples and dbt serving checks
- [x] Airflow hourly reconciliation and replay of saved S3 batches
- [x] Data quality, source freshness and CloudWatch logs
- [x] Verify host failure email delivery via SNS
- [x] Streamlit item search, raw market observations and historical queries
- [x] Shared read-only SQL tools with bounded queries
- [x] Live AI tool selection, bounded SQL execution and local document retrieval
- [x] Live verification of a cited documentation explanation
- [x] Offline tests, isolated integration tests and approved AWS pilot deployment

### V2 — Advanced Query & Market Analytics

- [x] [Historical price analysis](docs/ANALYTICS.md) with separate daily sources
- [x] Price changes, moving averages and volatility
- [x] Cross-market spreads, lowest-price and price-movement rankings
- [x] Bilingual charts, filters and ranked-item navigation
- [x] Research tools, [private MCP reader](docs/MCP.md) and in-session threshold alerts
- [x] Bounded PostgreSQL queries, verified index plans and ranked-result checks

The private deployment passed [host acceptance](STATUS.md) on 2026-12-29.
Live AI answers and automatic in-session price alerts passed on 2026-12-30.
Alerts require a connected tab. External notifications are disabled.

### V3 — Predictive Analytics & Market Intelligence

- [x] Fresh same-market bid–ask spreads and verified Steam activity
- [x] Price anomaly detection and interactive flags
- [x] Return, volatility and optional daily volume features
- [x] Separate next-close and seventh-day experimental forecasts
- [x] Walk-forward backtests against persistence on matched dates
- [x] MAE, RMSE, direction counts and bilingual replay charts

Open **预测与分析 / Forecasts & analysis** after selecting an exact variant.
In a [1,000-variant archive replay](docs/V3.md#reproduce-the-archived-benchmark)
the last-close baseline usually outperformed the price-only model.
Forecasting functionality passed host checks. Predictive value remains unproven.
The [annual history evaluation](docs/V3_YEAR_RESULTS.md) compares a 30-date
refit with up to 365 dates on matching targets. For the original 1,000
variants, pooled USD MAE rose 26.62% at one day and fell 2.46% at seven
days. Both remained above the last-close baseline.

### V4 phase one — Market risk center

Open **风险预警中心 / Risk center** above the price search. The [private
monitor](docs/V4.md) checks official Valve news and the BLAST tournament
calendar. It shows reminders seven days and one day before an event, along
with independently measured price moves. Select a matching catalog example
to view prices. The source and time window help assess a possible connection.
No model credit, external notification or trade is involved.

### V4.1 — Private favorites and alert review

Choose a variant and click **☆ 加入自选 / Add favorite** to save a 6h or
24h percentage rule. The [risk center](docs/V4.md) groups same-direction
market moves, keeps historical trigger evidence, and summarizes each UTC
day. Private pilot sessions share one watchlist. The worker checks all
favorites independently of the market-wide rankings.

### V4.2 — Private operations and costs

Open **运行与费用 / Operations and costs** in the private sidebar. Check
the last 24 expected market receipts, per-market quote eligibility, paired
daily coverage, Airflow status and local storage. The [operations guide](docs/V4_2.md)
explains logical backup rotation, isolated recovery, the same-volume limit
and the difference between manually observed bills and schedule estimates.

## Data Source

**Primary Source:** OpenSkin v1 API

Website: https://openskin.dev/

Planned marketplace coverage:
- Steam Community Market
- Skinport
- BUFF163
- YouPin
- CSFloat

The platform will analyze all supported item variants,
including wear categories and StatTrak versions.

Individual float values and paint patterns are outside
the initial project scope.

Historical 2026-10-28 validation found 38,043 tracked names across the five markets.
The 2026-12-27 live acceptance found 47,004 names, with catalog/bulk sets matching.
Positive ask coverage ranged from 64.82% to 86.09% in the measured snapshot;
coverage includes older quotes and does not guarantee freshness.
See [API validation report](docs/OPEN_SKIN_API_VALIDATION.md) for actual fields,
variant-count caveats, response sizes, and verified endpoint behavior.

The project does not support automated trading.

## Technology Stack

| Category | Technology |
|---|---|
| Programming | Python, SQL |
| Data Source | OpenSkin REST API |
| Scheduling | Amazon EventBridge |
| Data Ingestion | AWS Lambda |
| Raw Storage | Amazon S3 Bronze |
| Analytical Database | PostgreSQL staging / core / marts |
| Data Loading | Python validation and batch loading |
| SQL Transformation | dbt incremental models and tests |
| Workflow Orchestration | Apache Airflow |
| Raw Data Format | JSON (gzip where appropriate) |
| Query Interface | Parameterized, read-only SQL tools |
| Dashboard | Streamlit, Plotly |
| AI Interface | LLM tool calling + RAG for documentation |
| Pilot environment | Private Ubuntu EC2, PostgreSQL 16, Python virtual environments |
| Monitoring | CloudWatch, SNS, Airflow/dbt, PostgreSQL statistics |
| Cost Monitoring | AWS Budgets |
| Version Control | Git |

Services listed above represent the target architecture.
Local discovery, Bronze collection and catalog tools use the Python standard library.
The pilot separates always-on ingestion from PostgreSQL, dbt, Airflow and
Streamlit on one daytime host. It uses local documentation retrieval and
optional Nova 2 Lite explanations. Check [status](STATUS.md) for live results.

## Target System Architecture

The planned data flow is:

```text
OpenSkin API
  |-- EventBridge -> Lambda / Python hourly collector ----+
  |-- Airflow Backfill DAG -> Python historical worker ---+
                                                         |
                                                 S3 Bronze Raw JSON
                                                         |
Airflow ETL DAG: check batch -> Python validate / bulk load
                                                         |
                                                 PostgreSQL staging
                                                         |
                                                   dbt build / tests
                                                         |
                                              PostgreSQL core / marts
                                                         |
                                               Read-only SQL tools
                                                  /             \
                                             Streamlit       AI Agent
                                                                 |
                                                    RAG schema / metric docs
```

Hourly collection remains independent of Airflow ETL and controlled historical
backfill runs. Airflow manages downstream task dependencies, retries, dbt checks
and publication; a delayed backfill must not block current-price collection.
Both historical API backfill and replay of saved S3 batches must support checkpoints
and idempotent reprocessing. The hourly DAG reconciles saved S3 manifests.
The [provider workflow](docs/V1_OPERATIONS.md) publishes a separate daily snapshot.

PostgreSQL serves both dashboard and AI queries. RAG retrieves the data dictionary
and metric definitions; numerical price answers must come from SQL results.
The first approved integration environment is EC2. Host dependencies are
installed there so the local Python environment can stay unchanged.

## Data Architecture

### Bronze Raw Storage

The cloud collector writes `prices.json.gz` and `manifest.json` under
`openskin/prices/YYYYMMDDTHH0000Z/`. Conditional writes, versioning and
source and receipt times support audit and replay. The bucket is retained
when its stack is removed. The [retention policy](docs/DATA_MODEL.md#retention-and-reconstruction)
keeps 30 days of hourly database detail and long-term daily statistics and
S3 evidence. The policy has not yet been activated.

### PostgreSQL Staging and Curated Models

Python validates JSON and streams records into temporary staging. PostgreSQL
updates history, latest observations and daily sample aggregates atomically.
dbt builds serving views and runs quality checks. A separate operational ledger
links the five business tables to source batches.

| Table | Planned grain and purpose |
|---|---|
| `dim_item` | One unique item variant; unique `market_hash_name`, wear and variant metadata |
| `dim_market` | One marketplace; unique market code and expected refresh interval |
| `fact_price_history` | One item/market observation per immutable batch, including unavailable quotes, with source/observation timestamps and lineage |
| `price_latest` | Latest observed state per item/market; composite key `(item_id, market_id)`, with validity and freshness |
| `agg_price_daily` | Daily item/market metrics; composite key `(item_id, market_id, price_date)` |

History references the item and market dimensions. Latest/daily models derive from
validated history. Preserve original currency amounts alongside normalized USD
where available, without treating a missing quote as zero.

### Analytical Outputs and Open Modeling Questions

Curated PostgreSQL models provide latest prices and daily aggregates in V1.
Later versions add:
- Historical trends
- Market comparisons
- Price movement rankings
- Liquidity indicators
- Forecasting results

The [data model contract](docs/DATA_MODEL.md) defines ask as the primary measure,
batch-based observation history, correction handling and UTC hourly sample
aggregates. Daily means use hourly samples. The [listing-ask policy](docs/FRESHNESS.md)
requires two eligible markets for comparison. [AI approval](infra/host/README.md#private-dashboard-sessions)
is scoped to a single browser session. The pilot listener remains private.

The [history validator](src/openskin_history.py) keeps provider buckets
separate from observed asks. The first production import reconciled 475
responses and 2,875,401 daily points. See [coverage and gaps](STATUS.md#full-provider-run-2026-12-29)
for the distinction between completed requests and available prices.

## Update Frequency

- The collector runs hourly throughout the trial.
- The catalog CLI supports manual full snapshots.
- Airflow reconciles saved batches hourly while the host is running.
- An on-demand DAG handles bounded replay of saved hours.
- Each published live batch updates UTC daily samples.
- The manual `cs2_provider_daily` DAG imports provider history independently of S3 replay.
- The paired daily refresh starts at 08:15 UTC−07. V3 fits both horizons
  on demand using the published window. See [STATUS.md](STATUS.md).

Collection frequency does not guarantee that all
upstream marketplaces refresh at the same frequency.

## Getting Started

New collection tools require Python 3.11+ only; no third-party packages or
credentials are required. Run from the project root:

```powershell
python -m src.collect_openskin
python -m src.openskin_catalog --delay 2
```

The collector commits one gzip snapshot and manifest per UTC request-start hour
under `data/raw/openskin/bronze/prices/`. A repeated invocation verifies the
existing batch and skips the network. Incomplete/invalid or conflicting batches
are never substituted for a valid batch. This local CLI is manually invoked.
The [independent hourly Lambda](src/aws_collect.py) conditionally writes
`openskin/prices/<UTC hour>/` in S3 and preserves a pause marker on HTTP 429.

Catalog downloads use serial requests with a default two-second delay between
responses and the next request (configurable, never below one second). Each run
saves all raw pages and a reconciliation manifest under `data/raw/openskin/catalog/`.
Failures stop immediately, including HTTP 429; there are no automatic retries.
Failed catalog evidence stays in an `.incomplete-*` directory, not a complete batch.
The provider offers no snapshot token, so stable totals cannot prove point-in-time
consistency across the pagination window.

Both commands accept `--base-url` and `--output-root`. Raw artifacts are ignored
by Git and remain local. No AWS resources or paid services are used. In restricted
environments, network requests may require execution approval outside the sandbox.

Replay an existing response without contacting the API:

```powershell
python -m src.collect_openskin --input data/raw/openskin/20261029T033914Z/bulk.body
```

Replay without `--observed-at` records an unknown original observation time,
uses a content-addressed replay directory and records replay time separately.
Supply an original timestamp only with trustworthy collection evidence.
See [local ingestion report](docs/LOCAL_INGESTION.md) for evidence and limitations.

The discovery utility `python src/validate_openskin.py` now uses
`http.client.HTTPSConnection` with verified TLS. The original measurements
remain historical. See [V1 operations](docs/V1_OPERATIONS.md) for the
provider workflow, read-only evidence tools and retention checks.

## Testing

```powershell
python -m unittest discover -s test -v
```

Current executed checks and counts are recorded in STATUS.md. Tests use synthetic
responses and temporary directories; they do not depend on live API access.

## Development Roadmap

| Version | Focus | Estimated Effort |
|---|---|---|
| V1 | Ingestion, PostgreSQL/dbt/Airflow, dashboard and AI query | 84 hours |
| V2 | Historical/market analytics, dashboard and AI enhancements | +36 hours |
| V3 | Liquidity, anomalies and forecasting | +38 hours |

**Total Estimated Effort:** 158 hours

These are the revised proposal's planning estimates, not recorded time spent.
See [docs/ROADMAP.md](docs/ROADMAP.md) for the component breakdown and sequencing.

## Monitoring

The active collector reports successes and Lambda errors to CloudWatch.
SNS is configured for errors and an absence of successes over 90 minutes.
AWS Budgets monitors account-wide gross monthly cost before credits and tax.
Actual thresholds are 50%, 80% and 100% of $50. A forecast alert is set at
100%. Alerts do not stop spending.

The host template adds schedule delivery, disk and ETL failure monitoring.
Measure PostgreSQL growth, connections, slow queries and replay latency
through the pilot. Market-specific source freshness still needs validation.

Dashboard and AI tools must use read-only database permissions, parameterized or
allowlisted SQL, timeouts and row limits. Check AI answers against query outputs.
The optional documentation model receives a question and bounded excerpts.
It does not generate SQL or supply the displayed quote evidence.

## Data Usage

Market data is provided by OpenSkin.

The project will use documented API endpoints and
respect applicable data usage policies.

Redistribution permissions must be verified before
publishing complete raw datasets.

Market prices and forecasts are informational and do
not guarantee future trading outcomes.

## Documentation

- [AGENTS.md](AGENTS.md): Codex development instructions
- [docs/project proposal.docx](docs/project%20proposal.docx): Revised design and planning source
- [STATUS.md](STATUS.md): Current development progress
- [docs/ROADMAP.md](docs/ROADMAP.md): V1/V2/V3 implementation roadmap
- [docs/OPEN_SKIN_API_VALIDATION.md](docs/OPEN_SKIN_API_VALIDATION.md): Local API findings
- [docs/DECISIONS.md](docs/DECISIONS.md): Architecture decisions
- [docs/LOCAL_INGESTION.md](docs/LOCAL_INGESTION.md): Local collection and verification
- [docs/DATA_MODEL.md](docs/DATA_MODEL.md): Five-table observation and metric contract

## Future Improvements

Possible future improvements include additional
data sources, faster serving infrastructure, and more
advanced market analytics when justified by actual
requirements and measured performance.
