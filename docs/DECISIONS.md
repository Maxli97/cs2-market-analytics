# Architecture Decisions

## 2026-10-28 — Local OpenSkin discovery and next ingestion boundary

- Use the verified public v1 host `https://api.openskin.dev`, configurable in the
  validation CLI. The published OpenAPI server `api-v2.openskin.dev` returned
  503/degraded with older source data; do not silently fail over to it.
- Prefer one gzip `/v1/prices/all` snapshot for the next local Bronze collector,
  rather than 38,043 per-item requests. Measured: 6.60 MiB compressed,
  60.06 MiB decoded. Runtime memory and AWS suitability still require measurement.
- Preserve complete `market_hash_name` as source identity. Use catalog metadata
  for classification; name matching is exploratory until discrepancies are resolved.
- Preserve raw payloads locally, including source-provided nested variant data,
  without analyzing individual float or paint seeds. Normalized models must retain
  missing quote semantics and source timestamps.
- For this Windows discovery tool, Python orchestrates curl and profiles JSON.
  Default urllib received 403 while curl succeeded. This is an observed difference,
  not a proven cause or a production Lambda HTTP-client decision.
- Use root STATUS.md as the sole progress record. The user removed the redundant
  docs entry point; AGENTS.md now references the root file for reads and updates.

No AWS architecture was deployed or cost commitment made.

## 2026-10-30 — Adopt the revised proposal architecture and scope

Source: [project proposal.docx](project%20proposal.docx), including both its system
architecture and five-table PostgreSQL diagrams. This supersedes the original
README/roadmap target of S3 Silver/Gold Parquet, Glue and Athena; the 2026-10-28
API measurements and local discovery decisions remain historical evidence.

- Keep EventBridge + Lambda for independent hourly current-price collection.
  Preserve immutable raw JSON batches in S3 Bronze, with timestamps and lineage.
- Use PostgreSQL staging/core/marts for analytical storage and serving. V1 business
  tables are dim_item, dim_market, fact_price_history, price_latest and agg_price_daily.
  Staging and operational checkpoint/batch records are not part of that five-table count.
- Python validates and batch-loads source records; dbt performs SQL cleaning,
  deduplication, incremental transformations, relationship checks and daily aggregation.
  Airflow orchestrates ETL and separate checkpointed backfill/replay runs.
- Store source_updated_at separately from observed_at. Define a stable source record
  key and correction strategy before implementing idempotent loads; repeated hourly
  collection must not accidentally duplicate history or discard legitimate late corrections.
- Both Streamlit and the AI Agent use bounded, read-only SQL tools. RAG retrieves
  schema/metric documentation, while price answers come from actual SQL results.
  Require read-only permissions, parameterization/allowlists, timeouts and row limits.
- Start with local Docker PostgreSQL/Airflow. PostgreSQL provides relational modeling
  and indexed interactive queries, but database and orchestration hosting add ongoing
  costs and operations. Managed RDS/Airflow hosting remains to be evaluated, not assumed.
- Move dbt, Airflow, daily aggregates and AI/RAG query into V1; add AI tool/notification
  enhancements in V2; retain liquidity/anomaly/forecasting work in V3. Adopt proposal
  estimates of 84h, 36h and 38h, totaling 158h.
- Monitor collection failure (90-minute no-success target), quality gates, workflow
  retries/failures, per-market quote freshness and PostgreSQL performance. Planned
  AWS Budget notifications use 50/80/100% thresholds; the actual budget is undecided.

Implementation questions remain: canonical ask/bid/median semantics; history as
price changes versus valid observations; correction/dedup keys; day boundaries,
gap handling and weighting for daily metrics; exact ETL schedules, hosting,
retention and AI providers. These must be resolved before database constraints and
derived metrics are treated as authoritative.

The proposal's catalog/monthly volume estimates are assumptions, not new measured
results; retain the API validation report and JSON summary unchanged. The discovery
script remains compatible with the revised ingestion entry point, so this task
does not change its code or claim any new infrastructure has been implemented.

No AWS resources, databases, DAGs, dbt models or AI integrations were created in
this documentation alignment task. The user's revised proposal is retained byte
for byte and included with its related documentation in the synchronization commit.

## 2026-12-27 — Local Bronze and observation model contract

- Use the standard-library HTTPS client for new local collectors, with verified
  TLS, bounded gzip decoding, duplicate-key detection and no automatic retries.
  Sandbox networking failed with Windows 10013; approved execution outside the
  sandbox succeeded. Keep the original curl discovery utility for reproduction.
- Publish local gzip batches atomically and immutably. The request-start UTC
  hour is the live idempotency slot; response receipt is `observed_at`. Preserve
  exact source timestamps and wire/stored digests. Replay with unknown original
  collection time must keep that time NULL, not substitute replay time.
- Preserve catalog flags and exact names. Reconciliation records differences
  with name heuristics; it does not overwrite source metadata or discard variants.
- Adopt the [five-table model contract](DATA_MODEL.md): observation history at
  `(batch_id, item_id, market_id)`, ask as primary comparison measure, separate
  bid and native currency amounts without inferred FX. Preserve unavailable
  market states and NULL/zero/negative distinctions.
- Select latest by trusted observation time, retaining unavailable/latest-null
  states; never silently forward-fill a historical positive quote as current.
  Source freshness and collection freshness remain separate serving checks.
- Daily metrics are UTC hourly observation sample means with explicit coverage,
  not time-weighted or transaction means. Unknown-time replays do not contribute
  to latest or observation-day aggregates. Late observations require recomputing
  affected days; equal source timestamps do not erase later source corrections.

These are local implementation/modeling choices, not verified provider refresh
guarantees. Ask/bid semantics, historical endpoint grains and freshness thresholds
still require evidence before authoritative database publication. PostgreSQL,
dbt, Airflow and cloud deployment are not implemented by this decision.

## 2026-12-27 — Trial a daytime analytics host with independent collection

- Keep the price collection schedule hourly across all 24 hours. Choose
  07:00–19:00 daily at UTC−07:00 for the first EC2 analytics host pilot.
  The 31-day pilot aims for lower costs while accepting overnight downtime
  for database queries, Streamlit and AI. Evaluate 62 days after measuring
  storage, processing time and actual charges.
- At startup reconcile missing and unpublished UTC slots, including gaps
  older than the previous night. Preserve original timestamps and batch
  identities. Treat the collection alert independently of host uptime.
- Use [bounded schedules](AWS_COST_ESTIMATE.md) with explicit UTC milliseconds.
  The first cloud trial confirmed that second-only bounds fail resource creation.
- Use a private EC2 pilot with no inbound ports. The host role can read only
  the price prefix. Session Manager provides private access. Keep dependencies
  on AWS. Check any increase over the original estimate before provisioning.
- Load one saved batch per PostgreSQL transaction. Keep daily state in the same
  transaction, then run dbt serving views and checks. The read-only tools refuse
  untested publications. Keep model inference separate from price evidence.
- Keep local retrieval and read-only SQL available when model access fails.
  During acceptance the service required account eligibility verification.
  Leave optional inference disabled pending resolution.

## 2026-12-27 — Retain 30 days of hourly detail and long-term daily statistics

The owner selected a rolling 30-day PostgreSQL detail window. Keep daily
statistics by exact item variant, market and UTC date, together with the
item and market dimensions, latest state and batch lineage. Keep compressed
S3 Bronze snapshots and manifests for audit and historical reconstruction.

The [retention rules](DATA_MODEL.md#retention-and-reconstruction) preserve
latest references, account for late corrections and require a verified
restore before removals. Historical hourly comparisons beyond the window
will require reconstruction. The [capacity estimate](AWS_COST_ESTIMATE.md#first-live-capacity-check)
must be checked against measured growth. This decision records the design.
No deletion job, data removal, storage resize or S3 expiration was enabled.

## 2026-12-29 — Separate historical snapshots from observed asks

- Keep the five business tables unchanged. The provider schema records
  immutable request plans and wire responses, with one sparse JSON series
  per exact variant and market per revision. A bounded 30-date series
  supports item-level reads without a row per absent bucket. Use a new
  label for corrections and expose only the newest fully completed revision.
- Rebuild hourly evidence in scratch storage. Compare staging digests,
  daily values and current references before considering a reviewed UTC day.
  No automatic expiry is enabled.
- Use a fixed allowlist for research tools. The UI supplies the variant and
  date bounds. Optional model selection cannot submit arguments or SQL.
  The default path is deterministic while model eligibility is unresolved.
- Replace Windows curl in the discovery utility after a process crash.
  The historical measurements remain unchanged.

## 2026-12-29 — Query-time age limits and optional inference

- Adopt [market-specific source limits](FRESHNESS.md) based on the documented
  listing cadence plus one hour. Keep the two-hour observation guard and
  five-minute clock tolerance. Exclude replays and require at least two
  eligible markets for comparison. Never extend an old source time because
  the collector received a newer payload.
- Keep SQL and documentation retrieval available without model access.
  A failed tool-selection request stops further inference for that question.
  Only an explicit probe exercises Bedrock outside user-selected questions.

## 2026-12-29 — Public code, private query access (original trial)

- Source code can be redistributed. Keep the deployed service on loopback.
  Require the host operator to approve an individual browser session before
  any SQL, document retrieval or model invocation. Every approved session
  receives the same read-only query tools. Unapproved sessions get no fallback.
- Separate project API credits from personal subscriptions. The project ledger
  allows at most 90 percent of an explicitly verified allocation. No automatic
  rollover or paid fallback. Leave inference unavailable without a verified
  grant and a dedicated server-side key. Local tools remain available to
  approved sessions if the budget is exhausted.

## 2026-12-29 — Optional project inference

- Use a restricted project key and a verified, time-bounded promotional
  allocation for the private dashboard. Keep all account and grant details
  outside the repository. Never share a personal subscription login.
- The fixed Responses endpoint receives a question and tool descriptions or
  a question and selected documentation. The server supplies the SQL parameters.
  No raw query results go to the model. Explanations require a retrieved source
  path. Inference defaults off. The local route remains independent.

## 2026-12-29 — Bounded retry and final task notifications

- Permit one additional live price GET after a transient connection error,
  timeout, incomplete read or HTTP 500/502/503/504 without Retry-After.
  Check the UTC slot, pause marker and remaining runtime before the second
  request. Preserve the successful request's timestamps and exact bytes.
  Never retry HTTP 429. Keep whole-invocation retries disabled.
- Report terminal Airflow task failures through the existing host log metric.
  Use a post-build publication check only for scheduled reconciliation.
  A manual historical run has no obligation to contain recent live prices.
  The provider importer bounds its own retries and respects rate-limit pauses.

## 2026-12-29 — Localize presentation without changing item identity

- Use the same Valve game token for English and Simplified Chinese, including
  the original CS2 quality template. Ambiguous or absent terms keep their
  English identifier. Retain the original market name alongside any translated
  collisions. A browser switch must not affect a price, batch or timestamp.
- The Chinese label index is an offline build artifact. The dashboard never
  downloads translations or sends item names to a translation service.
  Chinese search matches must be confirmed against the exact database keys
  using the read-only role.

## 2026-12-29 — Guest statistics and separate AI approval

- Supersede the all-query application gate. Visitors who can reach the
  site may search items, read prices and history, and use local SQL and
  documentation retrieval in both languages. Database publication checks,
  statement timeouts, fixed queries, and result limits remain in effect.
- Only a user requesting AI gets a browser approval code. The service
  checks approval independently before tool selection and explanation.
  Missing, revoked or expired approval leaves local queries available.
  The operator-only command line probes remain explicit diagnostics.
- Network exposure is a separate decision. This change does not open any
  listener or allow direct database access.

## 2026-12-29 — Public dashboard entry design

Deferred after feasibility review. Keep the pilot private on its existing
schedule. The following describes a possible future deployment only.

- The requested entry is a Tailscale Personal Funnel on the existing daytime
  host. The connector uses userspace networking. No public database port,
  security group ingress, new EC2 host or paid domain is part of this design.
  Preserve the existing UTC−07 operating hours and independent 24-hour collection.
- Require HTTPS, a host-specific WebSocket origin and a loopback-only proxy
  with connection limits. Limit reruns on established browser sessions and
  simultaneous database connections. Cache bounded search and historical
  results only after checking the role and current publication. Never cache
  latest asks, eligibility, session permissions, questions or model output.
- A public hostname allows anyone to view statistics. AI requests still
  require a separately approved browser session and available project budget.
  The URL is not an authentication mechanism. Limit shared data accordingly.

## 2026-12-29 — Private V2 analytics and in-session alerts

- Keep the pilot private. Use the latest completed provider revision for
  historical rankings and a separate closed UTC calendar for observed means.
  One calendar alone supplies any trend. Preserve sample weighting, gaps,
  exact endpoints, tied marketplaces and lineage. See [analytics](ANALYTICS.md).
- Keep live ranking SQL on the governed serving view. Run it only on demand,
  with the same restricted transactions and timeout as individual reads.
  Check plans on the pilot before adding persistent indexes or derived tables.
- Keep all model-chosen tools argument-free. The application binds the exact
  selection. The independent [MCP reader](MCP.md) is a private operator
  subprocess with bounded arguments and no network listener or inference.
- At most five price rules per active tab, checked on refresh and every
  five minutes. Store only 50 session events. External delivery, persistent
  watchlists and overnight checks are outside this private release.

## 2026-12-29 — Keep daily summaries from the one-off hourly backfill

- For this separate backfill, process the public OpenSkin hourly responses
  in memory. Retain only UTC daily OHLC, positive price sums and means,
  returned and valid hour counts, coverage and batch provenance. The source
  digest identifies the response at receipt. Without the hourly body, later
  audits can verify retained summaries but cannot rederive every price.
- Keep this artifact independent of the OpenSkin native daily revision and
  the pilot's own observed asks. Do not fill missing days from other series.
  This choice does not change the AWS retention policy, S3 archive, alert
  settings or live collection schedule. No new AWS resources are required.

## 2026-12-30 — Promote hourly-derived closes to primary daily prices

- Publish the audited daily archive in a dedicated revision. Keep the native
  daily revision and the project's observed asks intact. A matching manifest
  reuses the verified import. Raw hourly responses are never reconstructed.
- Candles, changes, averages, volatility and movement rankings use the last
  valid hourly price on the exact UTC date. Keep partial bars and show valid
  hours. Same-date native daily prices provide an optional visual comparison
  and a signed close-minus-native difference. Never use one to fill the other.
- This is a single verified import with a fixed date range. Daily refresh
  scheduling or a change in the catalog requires separate work.

## 2026-12-30 — Schedule paired daily refreshes

- Use the existing daytime Airflow scheduler at 15:15 UTC (08:15 fixed
  UTC−07). Derive the previous completed UTC date from the interval end.
  First scheduled end is Dec 30 2026 at 15:15 UTC. Never extend EC2 hours.
- Continue to aggregate OpenSkin historical hours as the primary daily
  candles. Do not substitute the listing asks collected by the hourly
  pilot. Fetch independent native daily arrays for the same catalog and
  dates. Revisit three dates per run, widening to catch up within the visible
  30-date window. Persist daily summaries, coverage and batch identity.
- Freeze exact variant names for retries and serialize provider imports
  separately from live ETL. Honor the shared rate-limit pause. Publish both
  windows in one transaction. Keep old snapshots available for audit.

## 2026-12-30 — Separate numerical answers from method explanations

- The first live V2 check showed that a documentation-only model can
  mistake the absence of prices in its context for an empty SQL result.
  The application presents the selected statistics directly from verified
  query rows. The requested column appears first after market and date.
- For spread and trend tools the optional second call asks for a method
  explanation based on the retrieved passages. Neither SQL rows nor prices
  are included. Keep the citation checks and reject unsupported statements
  about availability of SQL results. Never retry on a rejected explanation.

## 2026-12-30 — V3 paired-horizon experiments

- Deliver direct next-close and seventh-day estimates from the verified
  30-date candle window. Use chronological, matched-date MAE and RMSE
  against a last-close baseline. Label the current-revision replay and
  overlapping targets. Withhold estimates when data or evaluation support
  is insufficient. See [V3 methodology](V3.md).
- Retrieve both daily sources from one restricted PostgreSQL statement.
  Keep native volume distinct from price coverage. Use only same-market,
  fresh, positive and uncrossed quotes for liquidity comparisons. The
  anomaly screen is limited to 50 candidate moves per market.
- No new infrastructure, model API calls, scheduled retraining, persistence
  of experimental predictions, trading or automatic anomaly notifications.
- The [OpenSkin HistoryPoint schema](https://openskin.dev/openapi.json)
  and actual non-Steam counts disagree. Preserve all source fields but use
  only Steam per-day volume as traded units. Keep the single-date board
  separate from the seven-date board. Never fill gaps to generate a rank.

## 2026-12-30 — One-off annual daily archive

- Keep a frozen paired 30-day seed plus 335 earlier dates independent of
  live serving. Retrieve all date ranges, even when probes were empty.
  Retain only native daily samples, hourly-derived daily bars and audit
  metadata. Never use sparse or absent data as evidence of zero trading.
- Run on the existing scheduled host, inside its daytime window, with one
  provider reader at a time. Respect the shared rate-limit pause and guard
  disk headroom, forecast archive size and attempt count. Do not expand
  storage, buy a subscription, change host schedules or invoke models.
- The private annual view exposes only a verified import. Daily-only
  storage permits checks of counts, source identity, bar feasibility,
  stored data digests and continuity of planned requests. Raw hourly
  responses are intentionally unavailable for subsequent replay.

## 2026-12-31 — Annual V3 training and matched evaluation

- Reuse the verified year archive. Retrieve at most 33 rows for an exact
  variant and require all 32 slices, both sources and five markets. A
  separate verified live publication replaces all overlapping calendar
  dates, including gaps. Do not blend versions or transfer missing quotes
  between sources. Keep request lineage per sample.
- Fit the same direct ridge model and last-close baseline for 1 and 7 days.
  Compare long and short histories on identical origins and targets as
  well as showing full walk-forward diagnostics. Model fitting is on demand.
  Do not report the difference between unrelated evaluation windows as skill.
- Reproduce the initial two 500-variant cohorts on the original Dec 28
  cutoff without changing their final 30 prices. Run a second comparison
  on Dec 29 using the entire fixed archive and the production Steam volume
  rules. Historical revisions may include data added after the replay dates.
- Resolve earlier corrections from completed rolling checkpoints only
  when those dates have left the live window. Bind the item, dates and
  maximum revision. Use each publication's own catalog position. Preserve
  positive samples against later nonpositive inputs, matching the daily
  publisher. Keep the frozen archive unchanged and show uncovered days.

## 2026-12-31 — Private risk monitoring

- The owner approved phase one on the existing daytime host after isolated
  validation. Reuse the current reader and compute. No new cloud resources,
  additional uptime, paid models, IAM changes, external delivery or public access.
- Separate official events from measured moves. A time and category match
  supports investigation without assigning a cause or predicting direction.
  Use the published dates, distinguish unavailable coverage and label the
  original Steam/BLAST sources, catalog scope and statistical limits.
- A bounded systemd job keeps the [V4 snapshot](V4.md) independent of browser
  sessions and ingestion. The original V2 threshold rules remain per session.
  Retain source receipts, publish atomically and alert in the private UI only.

## 2026-12-31 — Private V4.1 preferences and journal

- The approved single-owner pilot uses one persistent watchlist for private
  tunnel sessions. Do not expose it on a future shared public listener.
  Keep threshold preferences separate from the worker-owned alert archive.
  No PostgreSQL write privilege, additional uptime or outbound delivery.
- Use hourly 6h and 24h comparisons independent of top-mover selection.
  Group by exact name, window and direction. Preserve first-trigger evidence,
  suppress repeat endpoints and retain UTC discovery dates. The public V4
  snapshot and V2 session thresholds continue independently.

## 2026-12-31 — Private operational controls

- The owner approved isolation checks and deployment on the existing EC2
  and private imports of aggregate billing and budget data. No extra spend,
  IAM changes, paid APIs, notifications, public access or additional uptime.
- Retain two local logical archive generations for analytics and two private
  state copies on the existing volume. Rehearse on a socket-only disposable
  cluster. No automated production restore or source deletion. Track off-volume
  and full host recovery separately. See the [operating limits](V4_2.md).
- Show authenticated billing observations independently of deterministic
  estimates. Keep all private amounts, source files and backup artifacts out of Git.
