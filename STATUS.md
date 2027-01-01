# Project Status

Last verified: 2027-01-01 (UTC).

## Current phase

Private V4.2 is running on the existing daytime host. The full analytics
database passed an isolated logical restore on 2027-01-01 UTC. Data quality,
Airflow and private backup checks ran automatically at 00:25 UTC. The first
scheduled daily PostgreSQL dump is still pending. Local backup copies do
not protect against loss of the host volume.

Private V4.1 passed isolated and installed acceptance on 2026-12-31 UTC.
The private pilot now supports shared favorites, percentage rules, persistent
in-app alert history and daily review without additional cloud resources.

Private V4 phase one passed isolated acceptance and installed-app checks on
2026-12-31 UTC. The background risk monitor is enabled on the daytime host.

V1 pilot functional acceptance passed on 2026-12-29. The AWS trial remains
active on its original schedule. Three overnight cycles, the full provider
import, opt-in OpenAI answers with citations, AI session controls and
the host alarm email path passed. Bedrock remains disabled. The private V2
release passed functional acceptance on the same host. Private V3 passed
functional checks on 2026-12-30. Its forecasts remain experimental.
See [operational follow-up](#operational-follow-up) for
the limits of this acceptance.

The eight handoff files were absent in the actual clean workspace at
fbceb27b3b2d6957fba814a1e2ea7c7e386d0399. The user explicitly authorized rebuilding
them. Existing committed code and historical raw files were retained.

## Verified progress

### V4.2 · private operations release, 2027-01-01 UTC

- Added [quality, local recovery and cost controls](docs/V4_2.md) with
  restricted market and workflow reads, manual private billing observations
  and time-bounded estimates. All 438 offline tests passed, including
  inactive archive protection and schedule boundaries. Host preflight
  confirmed PostgreSQL 16, a roughly 8.7 GiB project database, about 77 GiB
  free and an active scheduler. Isolated inspection passed both before
  and after the UTC month boundary. All five workflows had succeeded and
  all 24 expected publication slots were verified. The restricted reports
  correctly differentiated temporarily stale market quotes from missing
  ingestion. The private journal and dated billing observation were copied
  and restored in isolation, including two referenced feed files. The
  production watchlist had no stored preferences to copy.
- Recovery started after the 23 UTC batch passed publication. The consistent
  logical dump took 202.89 seconds and used 1,371,066,615 bytes. Recovery
  to a temporary PostgreSQL 16 cluster with a separate local socket took
  1,082.19 seconds. All 20 tables and 26,938,340 rows matched, including
  23,031,960 hourly facts, 98 ingestion receipts, 1,034,088 annual series
  slices and 470,040 rolling series. The latest receipt, ledger and annual
  identities matched. A restored mart was queried. Temporary cluster
  cleanup and denial of dashboard access to the dump were verified.
- Release `6ecb91f` added inactive-slot checks and the daily schedule estimate.
  All 46 targeted host tests passed. The isolated and installed private UI,
  billing month rollover, guest exclusion, dashboard regression and real
  loopback WebSocket checks passed. The V4.1 timer also ran at 00:14 UTC
  during recovery. The first automatic V4.2 check at 00:25 UTC observed
  all 24 Dec 31 slots with no missing or duplicate receipts, 108,894 eligible
  asks, all five workflow checks, and a normal wait for the next daily refresh.
  Free space was 75.5 GiB. The first scheduled database backup is due
  Jan 1 at 21:28 UTC. No new cloud resources, IAM policy changes, paid
  billing calls or external messages. Private amounts remain outside Git.

### V4.1 · private favorites and alert journal release, 2026-12-31 UTC

- Added persistent exact-variant rules, independent five-market comparisons,
  directional grouping, persistent cooldowns, searchable daily history and
  a bilingual UTC digest. [User and operating notes](docs/V4.md).
- All 392 offline tests passed, including 27 new favorite, price, privacy
  and journal tests. Both updated host scripts passed shell syntax checks.
  First isolated acceptance passed 55 targeted tests, both languages and
  exact-variant persistence across sessions. The 100-variant comparison
  took 0.093 seconds, with 396/500 six-hour and 398/500 24-hour usable pairs.
  The install preflight caught an existing host-specific dashboard service
  definition before any replacement. Use a dedicated preferences drop-in
  and recheck the installed mount instead of replacing the unit.
- Before the upgrade, the original V4 timer completed naturally at 21:14
  and 22:14 UTC with all ten price screens. The last pre-upgrade timer
  activation was 23:14 UTC.
- The verified `aa51bd0` release passed another 55 host tests, the 100-item
  comparison (0.074 seconds, same usable counts), a live threshold trigger
  and same-batch replay in an isolated store. The bilingual flow passed add,
  edit, preview, new session, pause, digest, history and removal checks.
  Dashboard access and annual regressions passed. No production favorite
  was added. The owner-authorized pilot uses one shared, private list.
- The original unit was preserved. Only the dedicated preferences directory
  was added to dashboard write access. Verified the live mount, loopback
  listener, Streamlit WebSocket controls, service health and enabled timer.
  Installed execution at 23:16 UTC and a same-hour repeat both produced
  371 raw screen hits, 365 grouped market alerts, 359 variants and six
  same-direction multi-market groups. The UTC digest counted one checked
  hour. The initial journal used 480 KiB. The full monitor directory used
  864 KiB after replay. The next automatic run of the upgraded worker and
  overnight restart have not yet been observed. No billing claim is inferred.

### V4 phase one · private risk center release, 2026-12-31 UTC

- Built the [risk center](docs/V4.md), joining Valve item notices and
  tournament reminders with separate six-hour and daily price screens.
  The bilingual reader shows source coverage and scoped catalog examples.
- All 365 offline tests passed on Windows. The release and bootstrap shell
  scripts passed syntax checks. Live HTTPS reads of both Valve feeds agreed
  on two item events. BLAST yielded 22 upcoming listings. The integrated
  snapshot round-trip used real feeds and a stub price reader. The pinned
  game's 107 Covert weapon rules covered all 892 non-souvenir Covert weapon
  variants in the verified local catalog.
- Initial host testing returned all five six-hour markets but timed out on
  daily checks. Moving the date equality after the bounded shortlist restored
  all ten market windows without extending the five-second statement limit.
  The isolated diagnostic checked percentages, catalog coverage and bilingual
  navigation. Corrected a separate Hand Wraps matching gap and added an exact
  host assertion. The final host cohort included 470 glove variants.
- Release `35fc52b` matched the verified GitHub archive. The isolated host
  passed 28 targeted tests, the new risk suite and the dashboard and annual
  regression suites. All ten price windows were available. The integrated
  refresh took 9.29 seconds. The V4 UI passed again using the installed
  application and its own service snapshot, including navigation back to
  the selected exact variant. Dashboard health passed on loopback only.
- At 20:29 UTC the installed worker returned 209 six-hour flags using the
  19:42 UTC batch and 167 Dec 30 close flags across 368 distinct variants.
  Results are capped per market and window. Both matched Valve notices
  were historical. The calendar returned 22 upcoming tournaments. The
  new monitor's state directory used 352 KiB. No paid inference or external
  alerts were enabled. This measurement is independent of billing.
- The first service run succeeded. The hourly timer was active and enabled
  with the next trigger at 21:14 UTC. Natural timer execution and the next
  morning refresh were not yet observed during this release check.

### Annual Dashboard integration and V3 comparison, 2026-12-31 UTC

- The released dashboard reads verified annual slices for one exact item and
  overlays the paired rolling publication on matching dates. Trend controls
  include the fixed archive and up to 365 recent dates. V3 compares its
  longer replay against identical test origins from a separate 30-day refit.
- The initial 1,000-variant archive was identified and its checksum and
  membership were verified locally. All 334 offline tests passed, including
  calendar, provenance, future-price perturbation and matched-target checks.
- The first live comparison identified stale receipt labels on missing
  Steam volume samples. All 150 overlapping item-market dates for the
  reference variant had the same prices, coverage and volume. No receipt
  mismatch occurred on reported values. Volume receipts are now omitted
  for missing counts and retained for zeroes. A bounded read view projects prior
  daily updates after they leave the live 30-day window. The revised
  host test verified real source references and both calendar selectors.
- The first pass exactly reproduced the four archived eligibility and
  baseline results. At the original cutoff, 1-day pooled MAE grew 26.62%
  and 7-day MAE fell 2.46%. Matched median per-series percentage errors
  fell for both horizons. A second evaluation adds a symmetric sensitivity
  check while preserving the untrimmed results. The two runs agreed on all
  96 common aggregate values across four reports. At the full Dec 29 cutoff
  the 1-day MAE grew 21.84% and 7-day MAE fell 7.21%. Direction accuracy
  fell at both horizons. See [matched evaluation](docs/V3_YEAR_RESULTS.md).
- The app now defers the annual lookup and forecast fitting on unrelated
  pages. Both 30-date and longer estimates are available for comparison.
  Release `46a0179` passed 337 offline tests, 42 targeted host tests and
  all five isolated host suites before installation. The verified installed
  files matched the approved digest. The installed annual reader, corrected
  receipts, fixed and rolling charts, horizon switch and both languages
  passed Streamlit AppTest. Dashboard and Airflow stayed private and active.
  A separate browser render checked 365 daily bars and 353/341 complete
  replay dates on synthetic data. No new host or paid inference was used.

### One-year daily archive, verified 2026-12-31 UTC

- The agreed calendar is Dec 30 2025 to Dec 29 2026 inclusive. Reuse
  the final 30 closed dates from the paired publication. A five-name
  availability probe returned 335 earlier dates for Steam. On other
  markets the first returned dates in this sample were in late June.
  These observations do not establish full-catalog coverage.
- Added a finite [worker](src/annual_history.py), [archive](warehouse/annual.sql),
  [manual DAG](dags/annual_history.py) and [audit](src/audit_annual.py).
  The plan covers 47,004 exact variants, five markets and both series in
  2,090 requests before retries. The 24 focused offline checks passed.
- Frozen seed 1000005 plus all 335 earlier dates passed. Work started
  Dec 30 at 21:42:52 UTC. Airflow resumed at ordinal 44 and rescheduled
  ten times. The last response arrived Dec 31 at 01:35:14 UTC. The final
  audit committed at 01:44:33 UTC. The annual DAG and four overlapping
  hourly runs succeeded. All 2,090 planned requests, including 22 for the
  last four variants, had distinct request and response digests. No 429
  pause occurred. No extra host time, resize or paid API was needed.
- Re-read the stored data, checked the seed receipts, recomputed the plan
  and per-request daily hashes, checked OHLC arithmetic, date boundaries,
  volumes and item sets. A separate SQL aggregation over the published
  view found exactly 365 requested dates per series and confirmed all
  counts. The dashboard role could read the published view, with no UPDATE
  or direct checkpoint access. The original 30-day live window was intact.

| Market | First date | Primary / native dates reported | OHLC rows | Native rows |
|---|---|---:|---:|---:|
| Steam | 2025-12-30 | 365 / 364 | 6,948,024 | 6,429,486 |
| Skinport | 2026-06-22 | 190 / 190 | 681,299 | 681,499 |
| BUFF163 | 2026-06-27 | 185 / 185 | 4,694,363 | 4,694,363 |
| YouPin | 2026-06-27 | 185 / 185 | 4,655,386 | 4,655,386 |
| CSFloat | 2026-06-30 | 183 / 183 | 5,155,264 | 5,155,264 |
| **Total** | | | **22,134,336** | **21,615,998** |

- Across the 235,020 item-market pairs per source, 323 primary and zero
  native series had 365 positive dates. At least 180 positive dates were
  available for 81,401 primary and 80,718 native series. Gaps within
  observed market coverage include Aug 26 (BUFF and YouPin), Dec 21
  (Skinport) and Dec 28 (Steam native). These gaps remain unfilled.
- Annual tables and indexes used 1,353 MiB. About 79 GiB remained free.
  All 327 offline tests passed. The post-run billing review found no
  separate additional charge, but metering was still incomplete. Private
  billing totals are excluded from Git. See [archive operations](docs/ANNUAL_HISTORY.md).

### V3 private release, 2026-12-30 UTC

- Added the [forecast and analysis panel](docs/V3.md) with independent
  one- and seven-day ridge models, chronological replay, MAE/RMSE and
  persistence comparisons. Activity, anomaly and spread screens use
  existing data and the restricted SQL reader.
- A fixed 500-variant archive benchmark favored persistence over the
  price-only model. Model MAE was lower for 53 of 868 eligible market/item
  series at one day and 258 of 862 at seven days. Withhold unsupported
  estimates. The initial candidate passed 318 offline tests, including
  future perturbations, calendar gaps, paired errors, zero MAD and
  unreported volume.
- The first isolated host check found undocumented non-Steam daily counts.
  V3 now excludes them from all activity and model inputs. The complete
  seven-day Steam board was empty, so a separate single-date board was
  added. All 319 offline tests passed.
- Release `d14a860` passed the isolated host checks. The installed files
  matched the candidate hash. Restarted only the dashboard. PostgreSQL
  reads, Streamlit health, the existing scheduler and private listener were
  healthy. No chargeable model call, new dependency or resource was needed.
- The restricted reader rechecked both horizons, single-item and global
  diagnostics, and the bilingual selection flow. For one reference variant,
  four of five markets qualified for both forecasts. The fifth lacked
  consecutive closes. The Dec 29 origin targets Dec 30 and Jan 5. In the
  installed directory, two anomaly screens, a spread screen and both
  activity screens took 0.228–0.919 s each. The single-date Steam and
  CSFloat spread boards each returned 20 rows. The seven-day board stayed
  empty rather than substituting incomplete volume.
- A separate browser render of the same chart builders on archived data
  verified 18 one-day and six seven-day replay dates, a flagged move and
  hover values. The host UI checks used Streamlit AppTest. Existing K-line,
  ranking navigation, MCP and guest/approval tests passed in isolation.
- A second, non-overlapping group of 500 variants confirmed the weak
  benchmark. Across 1,000 variants the price-only model had lower MAE for
  107 of 1,635 eligible series (one day) and 464 of 1,624 (seven days).
  These are historical simulations on the same 30 dates. No live forward
  accuracy or advantage over persistence has been established.

### Live V2 research and price alert acceptance, 2026-12-30 UTC

- The initial browser test used the actual project model for four Chinese
  questions, with eight budgeted requests. All four routed to the intended
  tool and cited the retrieved guide. Independent arithmetic matched the
  eligible spread, seven-day change, volatility and 30-day moving average.
  Three explanations also claimed the price inputs were unavailable, despite
  SQL displaying the results. Release `2f600d8` makes the requested values
  explicit and limits these explanations to calculation rules.
- All 303 offline tests, 38 targeted host tests and the isolated Streamlit
  and MCP checks passed. See the [regression tests](test/test_live_answer_contract.py).
  The deployed files matched the verified candidate. The same four questions
  passed in the live private browser after deployment. Each used OpenAI tool
  selection and a cited explanation, with eight requests in the second round.
  Price evidence stayed in the application. Change, volatility and average
  outputs agreed with independent Decimal calculations on the daily closes,
  including unavailable indicators. The price comparison matched the two
  eligible asks at query time.
- Without a click or refresh, the alert panel rechecked at 19:39:33.506 UTC,
  300.114 seconds after the baseline. An equality match retained just one
  event. A waiting rule and an expired quote generated none.
- In a separate connected browser session, selected two genuine CSFloat
  price changes from the incoming snapshot before normal hourly publication.
  Three rules were waiting with no events at 19:43:54 UTC. Automatic checks
  at 19:48:54, 19:53:54 and 19:58:54 remained clear. At 20:03:54 the next
  scheduled check recorded exactly one upward and one downward crossing.
  The stricter downward threshold stayed clear. Both records matched the
  19:42:07 UTC receipt. No manual refresh, synthetic quote or early ETL run
  was used to produce the events.
- Both temporary AI grants were revoked. All test rules, tabs and the
  temporary forwarding session were closed. No CLI login cache files or
  tunnel processes remained. No external price notifications were sent.

### First scheduled daily publication, checked 2026-12-30 19:23 UTC

- Airflow started the scheduled job at 15:15:00 UTC. The OpenSkin history
  endpoint returned HTTP 525 at 15:49:35. The second task attempt reused
  636 saved requests, fetched the remaining 314 and published both series
  at 16:19:10 UTC. No manual retry was needed. No rate-limit pause or DAG
  import errors were present. The next scheduled run is Dec 31 at 15:15 UTC.
- All 950 checkpoints passed a read-only repeat of the worker's validation.
  Each market and interval had 95 distinct requests and response digests.
  The catalog had no additions or removals. Both views exposed revision
  1000005, Nov 30 through Dec 29 UTC, with 47,004 variants and 235,020
  item-market series each. Every Dec 29 value and source reference matched
  its saved daily checkpoint. This checks ingestion, not completeness of
  the market's underlying hourly feed.
- On Dec 29, 31,092 variants had at least one valid close. There were
  100,237 positive closes and 100,225 positive native prices, with 100,225
  matched item-market pairs. Twelve Steam closes lacked a positive native
  counterpart. Only 249 candles had all 24 valid hourly prices. The maximum
  valid hours per item were 18 for BUFF and YouPin, 19 for CSFloat, 14 for
  Skinport and 24 for Steam. The three-date refresh also recovered 405
  Steam item-day records for Dec 28. No prices were imputed.
- The system journal ended the previous boot at 02:01 UTC and recorded
  startup at 14:00 UTC. All twelve overnight S3 hourly slots contained a
  nonempty payload and manifest. All 2,820,240 overnight rows were published
  and tested by 14:09:31 UTC. The project's separate live collection had all
  24 Dec 29 UTC slots. All 69 slots from Dec 27 22:00 through Dec 30 18:00
  were unique, published and tested.
- Private dashboard health and the scheduler were active. Host Streamlit,
  local research, MCP and all four ranking checks passed under the restricted
  reader. The top two results per board reconciled. Queries took 1.616–1.730 s.
  The root filesystem reported 12% used and 81 GiB free. PostgreSQL reported
  5,445 MiB for the project database, including 357 MiB for rolling series
  and 15 MiB for their checkpoints.

### Paired daily refresh, 2026-12-30 UTC

- Added the [08:15 UTC−07 Airflow DAG](dags/rolling_daily.py), a
  [resumable worker](src/rolling_daily.py), paired [publication](src/publish_rolling.py)
  and [read views](warehouse/rolling.sql). The first target is Dec 29 UTC.
  Both sources use the same frozen catalog and normally revisit three
  closed dates. The dashboard tracks per-date receipts and displayed lag.
- Release `413d784` was installed on the original daytime host. Its digest
  matched the candidate. Airflow reported the DAG active and unpaused,
  no import errors, and the first run due Dec 30 2026 at 15:15 UTC.
  The interval template resolved to Dec 29. No new AWS infrastructure,
  extended operating hours or paid model calls were needed.
- All 299 offline tests and 28 targeted host tests passed. Real PostgreSQL
  rollback checks covered paired publication, gaps, corrections, resume,
  same-date replay and two successive 30-day windows. A simulated
  47,004-variant run used 950 synthetic responses and took 66.87 s before
  the read checks, excluding API delays. A single item read took 0.008 s
  and a 20-row gainers query took 1.995 s. No trial rows remained.
- Ten separate live API probes for five public variants returned the target
  date on both endpoints in all five markets. Before activation both
  live series ended Dec 28. Dashboard, MCP, research and ranking host checks
  passed. See the [operating procedure](docs/V1_OPERATIONS.md).

### Primary hourly-derived candles, 2026-12-30 UTC

- The new [importer](src/load_candles.py) checks the pinned daily archive,
  all pages, five market totals and stored coverage before publishing a
  complete revision to [the serving view](warehouse/candles.sql).
- The dashboard defaults to [candlesticks](dashboard/candle_chart.py).
  Trends, rankings and research tools use closes. Native daily values are
  separate cross-checks. Exact dates and hour counts stay visible.
- The private, encrypted S3 transfer archive contains 475 daily files and
  475 matching digests. The host verified the entire file hash. A complete
  isolated PostgreSQL transaction reconciled the data and rolled back.
  The production load published revision 1. Replay reused the same revision.
  All 235,020 series and 3,009,908 daily rows matched, including 2,972,609
  days with valid prices. The native daily revision is still present.
- The new tables and indexes used 149 MiB and 83 GiB of disk remained
  available. The dashboard role could read the new view but could neither
  update it nor read the backing table. The four ranking checks passed.
  Gainers and losers took 0.953 s and 0.929 s respectively, including
  connection setup. Both retained the existing five-second deadline.
- Release `5018308` passed host acceptance. The isolated and installed
  Streamlit checks exercised both chart modes, the comparison table, SQL
  research tools and MCP. The restricted-role and session tests, scheduler,
  private loopback listener and dashboard health checks passed. The host
  continues to run on its previous schedule.
- A standalone browser render of the same chart code against one verified
  30-day BUFF163 series showed 18 up and 12 down candles and 24 MA7 points.
  Explicit point colors were verified in the browser so a solitary MA30
  point also matches the legend. Hover values matched the installed reader.
- The color and tooltip update `301f0d9` passed the nine host chart tests
  and Streamlit interactions in both the candidate and installed directories.
  The deployed file digest matched, 281 offline tests passed, and the
  dashboard and scheduler were active. The user's desktop tunnel was
  disconnected. Browser rendering was verified separately from the host
  Streamlit session. The primary snapshot ends Dec 28 UTC, with no new
  recurring job or change to overnight collection.

### Independent daily summaries from hourly history, 2026-12-30 UTC

- The one-off local import queried 47,004 exact catalog names across five
  markets for 2026-11-29 through 2026-12-28 inclusive. The date range was
  fixed before UTC midnight. All 475 batches succeeded, including the
  five reused sample batches and five final four-name requests. Receipts
  span Dec 29 23:48:52 to Dec 30 00:32:11 UTC.
- The [collector](src/hourly_daily.py) validated hourly response scope,
  item sets and UTC buckets in memory. It retained independent daily OHLC,
  counts, price sums, means and batch provenance. No hourly bodies were
  written. No AWS infrastructure, production tables, serving views, model
  calls or existing retention settings were changed.
- The [audit](src/audit_hourly_daily.py) verified 95 pages, 475 file digests,
  request identities, 235,020 unique market/item series, daily counts and
  monetary consistency. This verifies saved summaries, without replaying
  discarded hourly responses. 34,115 variants had at least one valid price,
  including 14,140 with at least one valid day in each of the five markets.

| Market | Returned hours | Positive hours | Daily rows | Days with a positive price |
|---|---:|---:|---:|---:|
| Steam | 3,000,077 | 3,000,077 | 499,698 | 499,698 |
| Skinport | 168,542 | 168,542 | 96,624 | 96,624 |
| BUFF163 | 17,699,859 | 17,185,279 | 775,545 | 757,162 |
| YouPin | 17,623,541 | 17,110,770 | 772,218 | 753,302 |
| CSFloat | 19,791,339 | 19,791,339 | 865,823 | 865,823 |
| **Total** | **58,283,358** | **57,256,007** | **3,009,908** | **2,972,609** |

- No Skinport hours on Dec 21 or Steam hours on Dec 28. The hourly-derived
  Steam series has 134,507 more item-day rows in total than the prior native
  daily revision. The two measures remain separate. No gaps were filled.
- Compressed responses totalled 191,156,756 bytes. Compressed day files
  totalled 54,397,842 bytes. The [export](src/export_hourly_daily.py)
  produced a 41,002,506-byte ZIP. Verified CRCs, market row counts, catalog
  and daily coverage, and receipt totals. Data and archives remain outside Git.
- All 266 offline tests passed. See the [import procedure](docs/V1_OPERATIONS.md).

### V2 private release, 2026-12-29

- Added daily trends, moving averages, volatility, ranked live spreads and
  historical changes with per-item drill-down. The bilingual dashboard uses
  separate provider and observed calendars. See [metric definitions](docs/ANALYTICS.md).
- Added three bounded research tools, a [private stdio reader](docs/MCP.md)
  and session-scoped in-app price alerts. AI approval is unchanged.
- All 244 offline tests and Python compilation passed. In an isolated release
  directory, the restricted dashboard user passed 37 V2 unit tests, both
  Streamlit suites, reader smoke checks and all four MCP tools. Verified
  bilingual controls, chart filters, ranked-item selection, transient alert
  creation, manual checking, removal and session-level AI approval isolation.
- Each global query returned 20 rows. Recomputed the first two results of
  each from separate quote or snapshot reads. All matched. Timings for
  one sequential run, including connection and role checks, were 1.817 s
  for lowest ask, 1.691 s for spread, 0.993 s for gainers and 0.923 s for
  losers. Plans used existing indexes including history_item_market and
  ingestion_batch_observed for live queries and run_pkey for snapshot
  selection. Kept the five-second statement timeout and existing indexes.
  This measures a single user, not concurrent capacity.
- Backed up the previous application files and installed the selected
  dashboard, guide and test files from `3148e76`. SHA-256 matched before
  and after installation. Restarted only Streamlit. The dashboard health
  endpoint, scheduler, SQL and retrieval checks passed. The V2 suite also
  passed in the installed directory. Verified a rendered trend chart and a
  live ranking through the existing private browser connection. The service
  still listens on loopback. No AWS resource or access change.
- The current OpenSkin import ends 2026-12-28 UTC. A reference item had
  142 positive points across 150 possible provider dates and markets.
  Observed history for that item covered just two closed UTC dates across
  five markets, including one partial day. Unavailable metrics stay blank.
  This initial round used test doubles for scheduled alerts and V2 model
  routing. Live acceptance followed on Dec 30. Streamlit logged a non-blocking
  width deprecation.

### Windows desktop launcher, 2026-12-29

- Created a user-local **CS2 Dashboard** shortcut and copied only the signed
  portable AWS client tools needed for repeat access. No machine-wide
  installation, permanent PATH change or long-lived credentials.
- Pinned the launcher process to its own Windows PowerShell module path
  after the initial shortcut test exposed an incompatible inherited security
  module. Retained Authenticode checks on both executables.
- Verified the installed shortcut started Chrome over the existing loopback
  tunnel, showing 47,004 variants and all three tabs. A separate offline
  launcher test exercised the time window, port conflicts, sign-in cancellation,
  wrong account, reconnect and cleanup. A fresh AWS sign-in from the shortcut
  has not been exercised end to end. The existing tunnel was left running.

### Public access deferred, 2026-12-29

- Added a loopback reverse proxy configuration, userspace Funnel service,
  origin checks, query limits, a short publication-aware cache and a browser
  rerun limit in candidate `5730ac3`. All 207 offline tests and the isolated
  host dashboard check passed. The candidate did not replace the running app.
- The owner chose personal use over the existing private SSM tunnel. Verified
  the desktop loopback listener and the open dashboard. No Tailscale device
  was enrolled, no public service was started and no inbound rule was changed.
  Public HTTPS and WebSocket access remain untested. Wait for a new request
  before resuming public rollout.

### Guest browsing and approval for model requests, 2026-12-29

- Replaced the original full-page gate with optional AI approval. Guest
  search, evidence, historical statistics and local documentation use the
  same restricted SQL tools. Model selection and explanation each recheck
  permission before spending. The network boundary remains unchanged.
- Deployed the dashboard changes from `04c9da9` after 196 offline tests
  and an isolated host AppTest. Two sessions could browse without approval.
  Approving one enabled only its AI checkbox, unchecked by default. Revoke
  and logout kept local queries working. The host check made no model calls.
- Verified the live Chrome tab from a fresh session. Search and both hourly
  and daily history loaded. A guest question returned SQL evidence and
  Chinese documentation. The project request count was unchanged. Streamlit
  and PostgreSQL still listen only on loopback. No public URL was created.

### Bilingual dashboard, 2026-12-29

- Added Simplified Chinese and English interface choices, localized SQL
  evidence and a Chinese query guide. All 191 offline tests passed.
- Matched 46,959 of 47,004 original catalog names against paired game
  localization tokens in a fixed [CS2 game-file export](https://github.com/ByMykel/counter-strike-file-tracker/tree/0a234f78bb1c201aa8505222343f4320a9086216).
  No translation service was used. Keep the remaining 45 original labels
  and retain every canonical English identifier. Production catalog coverage
  matched the local result. The host test verified Chinese and English search,
  language switching, stable selections, time windows, question text, SQL
  evidence, Chinese documentation and session isolation without inference.
  Added a dark theme to keep labels readable on a light desktop.

### Private desktop access, 2026-12-29

- Verified the live Streamlit dashboard in Chrome through an AWS Session
  Manager port-forward bound to desktop loopback only. Used temporary
  signed AWS client tools. No project dependencies were installed locally.
  Cleared the temporary CLI sign-in cache after the tunnel connected.
- Approved one browser session. The search page showed 47,004 variants
  and 48 publications. The selected item had 240 hourly rows, daily
  statistics and the Nov 29–Dec 28 provider revision. The optional AI
  control was available and unchecked. No inference request was submitted
  during this check. The service remains private and session-gated.

### V1 acceptance checks, 2026-12-29

- A live Streamlit AppTest used temporary session approval, the deployed
  project model and production read-only SQL. It selected `latest_prices`
  and cited the retrieved `docs/FRESHNESS.md` and `docs/DATA_MODEL.md`.
  Manual review confirmed the two query-time clocks and missing-ask rules.
  The first excerpts omitted the age table. The deployed retrieval change
  groups short Markdown sections and rejects unprovided Markdown paths.
- A single marked host log event at 21:07:09 UTC reached the project
  subscriber at 21:08:36 via the CloudWatch host alarm and SNS. The
  budget recipient was verified for all four notifications. No collection
  or ETL process was stopped. No budget threshold was changed. CloudWatch
  automatically returned to OK at 21:23:36. All four alarms were OK after
  the next collection. This was an injected log signal, not an actual outage.
- Release `95f2fa3` passed host validation. A second live documentation
  check correctly cited the supplied policy and explained the 7-hour Steam,
  70-minute Skinport and two-hour receipt limits, inclusive expiration and
  the two-market minimum. Deployed the retrieval and citation checks.
- The isolated correction test passed with 25 synthetic hours, a corrected
  ask at the same source time, a conflicting replay and late data across
  midnight. It reconstructed 120 compacted rows without changing the daily
  totals or the latest missing ask. The outer transaction rolled back.
  Zero live batches are old enough to remove. Dec 28 is the first complete
  UTC day and cannot qualify before Jan 28, 2027 at 00:00 UTC.
- At the pre-update check all 47 hourly batches had test marks. All 25 scheduled
  hourly DAG runs succeeded, as did the two manual DAG runs. The database reported zero
  deadlocks or invalid indexes. A small three-worker check completed 24
  bounded reads in 0.206 seconds with consistent counts. This single run
  does not establish a sustained load capacity.
- Release `cbd0e4a` passed 172 offline tests. CloudFormation reported one
  in-place code change to the collector and reached UPDATE_COMPLETE at
  21:18:18 UTC. The first scheduled invocation at 21:42 collected 47,004
  items in 6.66 seconds. HTTP fault paths were exercised with test doubles.
- All three production DAGs parsed with the final failure callback. The
  publication check passed in production and rejected the stale isolated
  database, as intended. The scheduler stayed active during the update.
- The 22:00 UTC scheduled task succeeded on attempt one in 49.3 seconds.
  The new 21:00 slot contributed 235,020 rows. Both dbt models and all
  ten tests passed. Each of the 48 UTC slots from Dec 27 22:00 through
  Dec 29 21:00 had a nonempty S3 snapshot and manifest. All 48 slots
  matched the tested ledger. Historical row counts and summed daily sample
  counts agreed at 11,280,960. All 26 scheduled hourly runs succeeded.

### Project inference verification, 2026-12-29

- Added an opt-in Responses API route for approved sessions. Local SQL
  execution and retrieval stay independent. A failed request cannot move
  traffic to Bedrock or another model. Deployed selected application files
  from `447b232` after checking the code digest and session isolation.
- A single approved live GPT-6 Luna call selected `latest_prices` for a
  synthetic question. All five raw market records matched an independent
  local SQL read. The project ledger settled one reservation. No market
  rows were sent to the model. Cited model prose has mock coverage only.
- Streamlit health passed on loopback. The approved-session model checkbox
  was enabled and unchecked. A simulated unavailable budget disabled it,
  retained the local evidence tables and made zero provider requests.
  Private session denial, isolation, revocation and logout checks passed.
- All 160 offline tests passed, including session denial, shared reservations,
  capped calls, expired grants, malformed usage and local fallback.

### Quote policy and Bedrock verification, 2026-12-29

- Profiled 46 tested hourly batches. At receipt the median source age of
  positive USD asks was 9 minutes for Skinport, 32 for CSFloat, 36 for
  Buff and YouPin, and 1,569 for Steam. All positive USD asks carried a
  source time. None was more than five minutes ahead of its receipt.
- The owner approved the [listing-ask policy](docs/FRESHNESS.md).
  134 offline tests passed. The isolated build passed 12 steps, including
  the fixed-clock test with 19 cases. Restored the isolated dashboard's
  SELECT grants after rebuilding its views. The live default grants already
  covered the views. Deployed the selected application files from `20342ab`.
  All ten production dbt tests passed. At 20:41 UTC, 16,239 variants had at
  least two eligible markets. Eligibility changes with the query clock.
  Streamlit health, eight metrics and the read-only assistant checks passed.
- One authorized Nova 2 Lite tool selection probe returned the account-level
  corporate customer verification requirement. No second request was sent.
  The Bedrock setting remains disabled. No support case was opened.

### Original private sessions and local spending guard, 2026-12-29

- Added a pre-query session gate and a shared, time-bounded local project
  ledger. The ledger reserves ten percent and does not measure a personal
  ChatGPT allowance. These checks preceded the project inference release.
  All 147 offline tests passed. The host AppTest used two independent
  sessions. Approval of one did not unlock the other. Revocation and logout
  both blocked subsequent reads. Unapproved sessions triggered zero SQL,
  research or explanation calls.
- Updated the existing dashboard with the access guard from `54e7145`.
  Streamlit health returned ok. Production AppTest showed one request code,
  no search, metrics or dataframes and zero queries before approval.
  The service could not write the approval directory. PostgreSQL and
  Streamlit remained bound to loopback. See the
  [operator commands](infra/host/README.md#private-dashboard-sessions).

### Full provider run, 2026-12-29

- Airflow completed `daily_20261228_v1` on its first task attempt from
  19:51:10 to 20:26:48 UTC. The 20:00 hourly ETL also succeeded. Revision 1
  covers Nov 29 through Dec 28, 2026 inclusive. The dashboard role saw
  47,004 unique names and 95 distinct requests in each of the five markets.
- The [read-only audit](src/audit_provider.py) matched all 475 request
  identities, response digests, counters, item sets, dates, prices and volume
  fields with the stored series. No catalog additions or removals. All
  235,020 item/market pairs were unique. The dashboard query for AK-47
  Redline (Field-Tested) returned 142 prices across 150 possible buckets.

| Market | Daily points | Zero prices | Empty series | Dates represented |
|---|---:|---:|---:|---:|
| Buff | 775,545 | 18,383 | 21,142 | 30 |
| CSFloat | 865,823 | 0 | 17,139 | 30 |
| Skinport | 96,624 | 0 | 31,245 | 29 |
| Steam | 365,191 | 0 | 16,913 | 29 |
| YouPin | 772,218 | 18,916 | 21,240 | 30 |

- An independent pass over the raw responses confirmed no Skinport points
  on Dec 21 and no Steam points on Dec 28. No timestamps fell outside the
  requested dates. This snapshot provides 2,875,401 of the 7,050,600 possible
  daily points (40.78%). There were 2,838,102 positive prices, 37,299 zeros
  and no negatives. Missing dates were left empty.
- 34,115 names had at least one point. Across all markets 80,087 series
  covered 30 days, 47,254 were partial and 107,679 were empty. Raw responses
  occupied 22,799,845 bytes. Provider tables including indexes and TOAST
  used 233.91 MiB. Root storage had 82.63 GiB available after verification.
- All 125 offline tests passed. Review delayed billing separately. This
  run used the existing host and its scheduled hours.

### Application acceptance, 2026-12-29

- Updated the existing pilot with selected application files from
  `23def16` over the original `e61cb24` archive. Verified their combined
  SHA-256 against Git. The original stack template still pins the older
  archive. No infrastructure resize, new paid model or automatic deletion.
- Production Streamlit health returned ok. The restricted reader smoke test
  passed. AppTest rendered eight metrics and three tables after a question,
  with no exceptions. The isolated provider question returned two tables,
  and its SQL tool covered 150 possible market dates for one item.
  Streamlit reported a future width API deprecation in logs.
- Isolated dbt build passed all 11 steps and the live dbt test passed all
  nine checks, including ledger versus daily coverage. The isolated retention
  fixture rejected a corrupted aggregate, preserved five latest references
  and rolled back the removal of 115 synthetic rows. No live data was removed.
- All four CloudWatch alarms showed OK with actions enabled. Delivery of a
  failure notification is untested. The three DAGs were active. Only the
  hourly reconciliation DAG had a next scheduled run.
- The live dry run for Dec 28 UTC reconstructed all 24 stages from S3.
  All batch and staging digests matched. Reconciled 5,640,480 samples and
  235,020 daily groups. No deletion was eligible or performed. A StatTrak
  query returned 225 hourly rows and 15 daily rows. The dashboard could
  read the provider view but could neither read raw responses nor insert
  series. These checks preceded the first production snapshot.
- In the 18:00 UTC collection slot, positive ask median source ages at
  observation were 23 minutes (Buff), 22 minutes (CSFloat), 4h03 (Skinport),
  31h11 (Steam) and 24 minutes (YouPin), truncated to whole minutes.
  No market has a verified v1 quote-age guarantee. The subsequent project
  age limits only govern comparisons of observed asks.

### Provider history, 2026-12-29

- Verified five 500-name daily responses for Nov 29 through Dec 28 UTC.
  All names were present, including 107 empty series. No gap filling.
  The complete 47,004-name plan is 475 serial requests. Separate provider
  tables retain request scope, raw wire bytes, revisions and sparse dates.
  The manual DAG has no recurring schedule. See the production results above.
- The isolated host database accepted five requests across three names.
  The incomplete revision exposed zero rows. Resume published 15 series
  and 417 points. Repeating the run added nothing. Airflow parsed the DAG.
- 120 offline tests passed with the dashboard, restoration and routing changes.
  The release includes bounded daily and hourly tools, optional model
  routing, gap reporting and an explicit per-day recovery audit.

### Overnight acceptance on 2026-12-29

- Host journals (UTC−07) showed shutdown at 19:00:47 on Dec 27 and
  19:00:49 on Dec 28. Boot logs resumed at 07:00:38 and 07:00:37 the
  following mornings. Scheduled Airflow runs processed 12 overnight slots
  each and finished at 07:07:58 and 07:08:57. All 23 hourly tasks succeeded
  on their first attempt. The separate replay DAG had one successful run.
- At 19:10 UTC, all 45 expected hours from Dec 27 22:00 through Dec 29
  18:00 UTC had nonempty gzip and manifest objects written in their slot.
  PostgreSQL had the same 45 distinct hours, all published and tested.
  Per-batch history counts matched the ledger. History and the sum of daily
  observed samples both reached 10,575,900. Latest held 235,020 rows.
- PostgreSQL, Airflow scheduler and Streamlit were active. Streamlit health
  returned ok. The cs2 database grew from 158 to 3,138 MiB. Root filesystem
  use grew from 4,520 to 8,277 MiB, with 84,870 MiB available (9% used).
  This includes system overhead. Recheck before extending the trial.
- All 109 offline tests passed again. No cleanup or deployment was performed.

### AWS acceptance on 2026-12-27

| Component | Observed result |
|---|---|
| Host | `cs2-v1-host`, t4g.large, encrypted 95 GiB gp3, Ubuntu 24.04, SSM online. Both schedules created, 07:00–19:00 UTC−07 through 2027-01-27. |
| PostgreSQL 16 | 47,004 item variants and five markets. History, latest and daily tables each held 235,020 rows for the first S3 batch. One batch tested with an S3 lineage URI. |
| ETL and dbt | Two models and eight tests passed, 10 total, no warnings or failures. First scheduled `cs2_hourly` run succeeded. |
| Replay | Triggered `cs2_backfill` for [22:00, 23:00) UTC. It skipped the published manifest, added zero rows and passed all 10 dbt steps. Samples, valid samples and aggregate ask sum were unchanged. |
| Serving | Dashboard SQL role was read-only with a 5 s timeout and no UPDATE on latest. PostgreSQL and Streamlit listened on loopback. Health returned ok. Streamlit AppTest passed default and StatTrak searches with eight metrics and no exceptions. |
| Evidence | The docs button rendered SQL and local documentation evidence. 146,533 of 235,020 observations supplied source times. No source threshold is verified, so zero asks qualified for fresh-price comparison. |
| Inference | Bedrock returned a corporate-customer verification requirement. Disabled `BEDROCK_MODEL_ID` in the live dashboard environment, restarted the service and verified the option is disabled. No support case was submitted. The original stack still has a model parameter. Keep it empty on any rebuild until access is confirmed. |

The [host runbook](infra/host/README.md) describes private forwarding.
The initial trial verified SSM terminal access. Desktop forwarding passed
on Dec 29. The [capacity calculation](docs/AWS_COST_ESTIMATE.md)
supports a first month at the initial rate. Two months need a storage review.

### Deployment and collection evidence

- EC2 launched the original `t4g.large` and verified the release archive.
  Scheduler rejected a first midnight more than five minutes in the past.
  CloudFormation completed rollback of that stack. Verified the old instance
  terminated before retrying. The revised combined template enables the next
  cron occurrence without a past bound, retaining the exclusive end date.
  Both start and stop schedules reached CREATE_COMPLETE with the host stack.
  The deployed archive is pinned to `e61cb24bbd997c9de5f20493b3bce26860560612`.
  Collection runs in a separate stack.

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
  over 31 days. With the actual 95 GiB volume, expected low-traffic cost
  is $37.46–40.46 before tax, credits and initial historical imports.
  The original 100 GiB estimate remains the approval baseline.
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

- All **109 offline tests passed** with `python -m unittest discover -s test -q`.
  Python compilation, Bash syntax checks and git diff checks also passed.
  Revalidated the existing real staging file and converted all 235,020 rows
  to PostgreSQL COPY input values, 47,004 per market. This was an offline check.
- Checked six points from the saved OpenAPI batch history example. Added
  deterministic 500-item planning, exact numeric decoding and response
  validation. Historical bucket prices stay separate from live asks.
  No history endpoint was called. See [data model](docs/DATA_MODEL.md).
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

## Operational follow-up

- Review [V1 operations](docs/V1_OPERATIONS.md) before the first live
  retention decision. No market history cleanup, S3 expiration or resizing is active.
  Confirm available backups and any open corrections, then obtain approval
  before live removal. Recovery checks include S3 replay, synthetic fixtures
  and the V4.2 local logical restore. Check backup age and rotation before reuse.
- Continue monitoring hourly coverage and growth. Check actual charges and
  storage before any extension. End-of-trial schedules do not remove storage.
- Keep Bedrock disabled while it requires account-owner verification.
  Confirm a new free-only grant before renewing project inference.
  Do not change the account plan or add a paid provider without approval.
- Verify fees and execution terms before interpreting asks as trade prices.
  Collection success alone cannot make an old source quote fresh.
- A multi-week load test and a full host backup restore have not been
  performed. A project alert was received. The pilot
  did not deliberately stop collection for 90 minutes or cross billing thresholds.
- The host alert drill exercised the log, metric, alarm, email and automatic
  recovery. Retry exhaustion and real provider faults were not forced in
  production. The post-build check requires a running Airflow scheduler.
- Track storage and index growth, peak load, backups, delayed charges and
  model usage. The $50 gross budget sends alerts. Obtain confirmation
  before adopting a configuration above the original $37.86–40.86 estimate
  for 31 days. The V1 pilot is authorized.
  Keep local dependencies unchanged. Install project dependencies only on AWS.

See [docs/ROADMAP.md](docs/ROADMAP.md) for V2 and V3 scope.
