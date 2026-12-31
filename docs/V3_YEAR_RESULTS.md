# Annual history and V3 forecast comparison · 2026-12-31

The longer training window did not improve all measures. In the direct
comparison to V3's original evaluation, pooled one-day MAE increased 26.62%
and seven-day MAE decreased 2.46%. Both horizons lost direction hits and
had higher USD error than carrying forward the last close.

## Protocol

[The comparison program](../test/compare_year.py) runs under the restricted
reader in the existing pilot. It accepts the verified original day-only ZIP
on standard input, checks its digest and the ten page/market digests, and
reads the same two groups of 500 exact variants. The retrospective replay
reuses V3's features and regularization and refits at each origin. Both
windows require the same variant, market, origin, target, actual close and
endpoint receipts. Use only targets already closed at the training origin.
The procedure reproduces all four original sample counts, matched-pair
counts, wins against persistence and ties before reporting either comparison.

- **Original cutoff** ends Dec 28, 2026. Use the exact original 30 dates
  (Nov 29 to Dec 28) for both models and prepend available prices from
  Dec 30, 2025 through Nov 28, 2026 for the longer fit. Up to 364 dates
  are available. Do not introduce later corrections or volume into that
  final 30-date sample. Steam has no eligible series on this cutoff.
- **Full archive** ends Dec 29, 2026. Use the same 1,000 variants with the
  verified 365-date archive, including its corrected final 30 dates. Native
  daily Steam volume can enter only if the original V3 completeness rule
  passes. No matched pair changed volume-input status between models.

In each comparison select the series eligible for the 30-day forecast at
that cutoff, then score both fits on precisely its test dates. The two
comparisons share many dates. Neither is an independent future experiment.
A series is one variant and one market. The model's full-history replay
shown in the app is a different statistic from the matched subset below.

## Matched errors

All monetary errors are in USD, pooled over individual predictions. Positive
reduction means a smaller error. The baseline is the last known close.

| Cutoff | Horizon | Series | Pairs | MAE 30d | MAE long | Reduction | MAE baseline | RMSE 30d | RMSE long | Reduction | RMSE baseline |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Dec 28 | 1d | 1,635 | 29,258 | 3.5972 | 4.5547 | −26.62% | 2.9861 | 92.8786 | 103.6324 | −11.58% | 89.1604 |
| Dec 28 | 7d | 1,624 | 9,735 | 10.8803 | 10.6124 | +2.46% | 9.1561 | 146.8016 | 146.8800 | −0.05% | 129.7204 |
| Dec 29 | 1d | 1,644 | 29,400 | 3.7242 | 4.5375 | −21.84% | 2.9806 | 95.1493 | 103.1701 | −8.43% | 88.9100 |
| Dec 29 | 7d | 1,632 | 9,776 | 11.3651 | 10.5453 | +7.21% | 9.2275 | 160.9258 | 152.5537 | +5.20% | 139.8107 |

| Cutoff | Horizon | Direction 30d → long | Long beats 30d by series MAE | Beats baseline 30d → long | Median item-market MAPE 30d → long |
|---|---:|---:|---:|---:|---:|
| Dec 28 | 1d | 35.52% → 28.20% | 1,085 / 1,635 | 6.54% → 10.46% | 2.318% → 2.095% |
| Dec 28 | 7d | 43.73% → 32.33% | 841 / 1,624 | 28.57% → 27.59% | 7.250% → 6.183% |
| Dec 29 | 1d | 35.48% → 27.83% | 1,083 / 1,644 | 6.45% → 10.89% | 2.350% → 2.121% |
| Dec 29 | 7d | 43.61% → 32.49% | 840 / 1,632 | 29.53% → 27.51% | 7.136% → 6.312% |

Direction hits require exact agreement among up, flat and down. MAPE is
computed per series using positive realized closes, then summarized by its
median. An item-market win counts once regardless of price or sample size.
Pooled errors give large dollar misses more influence.

## Sensitivity

CSFloat contributed most to the one-day deterioration at the original
cutoff. Its mean absolute USD error rose from 1.9575 to 5.5594 across
10,661 predictions. At the same time, BUFF163 and YouPin improved by 3.78%
and 14.53%. On Dec 29, CSFloat's one-day MAE rose from 1.9650 to 5.5240
while BUFF163 and YouPin improved by 6.15% and 18.32%.

After inspecting the primary results, we ran a diagnostic sorting matched
observations by the larger of the two absolute errors. Excluding the same
largest 1% (rounded down) from both sides changes the original-cutoff MAE
reductions to +6.17% for one day and −3.08% for seven days. For Dec 29
the corresponding reductions are +6.57% and −2.99%. This diagnostic is
sensitive to selection on realized outcomes. No such exclusion was used
for fitting, primary scores or publication.

## Limits

The matched comparisons have at most 18 one-day or six overlapping
seven-day targets per series. The reported 365 days describe the calendar.
Most markets contribute far fewer positive dates and some days have
partial hour coverage. Prices may include revisions published later. The
results cannot establish a durable forecasting edge. Use the [model and
coverage definitions](V3.md) when interpreting the dashboard.
