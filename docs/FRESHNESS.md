# Listing ask freshness

The project compares observed USD listing asks for the same exact item in
the newest live batch. Source freshness uses the marketplace's own
`updated_at`. Observation freshness uses the collector's response receipt
time. Both ages are measured at the same database query time in UTC.

## Policy approved on 2026-12-29

The [OpenSkin Pricing API](https://openskin.dev/) and its
[marketplace schedule](https://openskin.dev/why) describe a nominal refresh
cadence. Each project source age limit adds one hourly collection interval to
the corresponding cadence. This is an application tolerance, with no guarantee
that a listing is still executable. Steam uses the order book cadence here.
Its daily median and volume follow a different schedule.

| Ask source | Typical refresh | Maximum source age at query |
|---|---:|---:|
| Skinport | 10 min | 70 min |
| Buff163 | 30 min | 90 min |
| YouPin | 30 min | 90 min |
| CSFloat | 60 min | 120 min |
| Steam | 6 h | 7 h |

The receipt age limit is two hours on every market. Both limits are inclusive.
An eligible ask expires at the earlier of its source deadline and receipt
deadline. Refresh the page to recheck. A newly published batch can supersede
a quote before either deadline.

## Reasons for withholding an ask

- `absent_latest_batch` indicates the last known item is outside the newest
  published live schema-2 batch. `unverified_observation` rejects replay and
  legacy provenance. Untested publications block dashboard reads.
- `unavailable` includes missing, null, zero, negative and nonfinite asks.
  `unsupported_currency` includes unknown currency and non-USD quotes.
- `unknown` covers missing timestamps or missing age limits.
  `future_timestamp` rejects times more than five minutes ahead of the
  query clock. A source timestamp more than five minutes ahead of its
  original receipt stays disqualified even after the clock catches up.
- `stale_observation` means the collector receipt is too old.
  `stale_source` means the market quote exceeds the applicable source limit.
  `fresh` means both project limits passed for this query.

At least two distinct eligible markets are required for a lowest-ask
comparison. A single eligible market is shown individually. Equal minima
are reported together. Prices exclude project-side adjustments for fees or
currency conversion. Daily observed statistics and the separate provider
snapshot keep their original sample definitions.

## Operations

Apply `warehouse/ask_policy.sql` as the loader once after schema initialization
and before the dbt build. The transaction checks all five markets and refuses
conflicting configurations. Normal hourly runs leave the settings untouched.
`warehouse/freshness.sql` reports query-time status counts. A NULL source
limit withholds the market until a reviewed policy is applied.
