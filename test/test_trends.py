from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import unittest

from dashboard.trends import daily_trends


START = date(2026, 11, 29)
DAY = timedelta(days=1)
TODAY = START + 30 * DAY
RECEIVED = datetime(2026, 12, 29, 0, 30, tzinfo=timezone.utc)


def provider(prices, market="steam"):
    return dict(market_code=market, first_day=START, last_day=START + (len(prices) - 1) * DAY,
                request_id="request-" + market, wire_sha256="a" * 64, received_at=RECEIVED,
                revision=4, samples={(START + i * DAY).isoformat(): [price, 0, None]
                                     for i, price in enumerate(prices) if price is not None})


def observation(i, mean, valid=1, total=1):
    return dict(market_code="csfloat", price_date=START + i * DAY, mean_observed_ask=mean,
                valid_sample_count=valid, observed_sample_count=total, invalid_sample_count=0,
                missing_sample_count=total - valid)


class TrendTests(unittest.TestCase):
    def test_provider_calendar_and_lineage_even_for_empty_series(self):
        rows = [provider(["0.00", None, "4"]), provider([None] * 3, "buff")]
        points = daily_trends(rows, "provider", 365, as_of=TODAY)
        self.assertEqual([p["market_code"] for p in points], ["buff"] * 3 + ["steam"] * 3)
        self.assertEqual([p["price_date"] for p in points[:3]], [START, START + DAY, START + 2 * DAY])
        self.assertTrue(all(p["price"] is None for p in points[:-1]))
        self.assertEqual(points[3]["raw_price"], Decimal(0))
        self.assertEqual(points[3]["volume"], 0)
        self.assertIsNone(points[4]["raw_price"])
        self.assertEqual(points[4]["received_at"], RECEIVED)
        self.assertEqual(points[4]["request_id"], "request-steam")
        self.assertIsNone(points[-1]["valid_sample_count"])

    def test_provider_hidden_lookback_and_decimal_volatility(self):
        row = provider(["10"] * 29 + ["20"])
        point, = daily_trends([row], "provider", 1, as_of=TODAY)
        self.assertEqual(point["ma7"], Decimal(80) / 7)
        self.assertEqual(point["ma30"], Decimal(310) / 30)
        self.assertEqual(point["change_1d_pct"], 100)
        self.assertEqual(point["change_7d_pct"], 100)
        self.assertAlmostEqual(point["volatility_7d_pct"], (Decimal(10_000) / 7).sqrt(), places=24)

    def test_calendar_changes_can_span_breaks_but_rolling_metrics_cannot(self):
        for gap in (None, "0", "-1"):
            with self.subTest(gap=gap):
                row = provider([20, 10, gap, 10, 10, 10, 10, 10])
                points = daily_trends([row], "provider", 8, as_of=TODAY)
                self.assertNotEqual(points[1]["segment"], points[3]["segment"])
                self.assertIsNone(points[3]["change_1d_pct"])
                self.assertEqual(points[-1]["change_7d_pct"], -50)
                self.assertIsNone(points[-1]["volatility_7d_pct"])
                self.assertIsNone(points[-1]["ma7"])

    def test_observed_uses_completed_dates_and_exact_sample_weighted_sum(self):
        rows = [observation(i, Decimal("1")) for i in range(29)]
        rows += [dict(observation(29, Decimal("1.3333333333333333"), 3, 5), ask_sum=Decimal("4")),
                 observation(30, 999)]
        point, = daily_trends(rows[::-1], "observed", 1, as_of=TODAY)
        self.assertEqual(point["price_date"], TODAY - DAY)
        self.assertEqual(point["ma7"], Decimal(10) / 9)
        self.assertEqual(point["ma30"], Decimal(33) / 32)
        self.assertEqual(point["observed_sample_count"], 5)

    def test_absent_day_and_all_invalid_day_differ(self):
        rows = [observation(29, None, 0, 7), observation(27, "1.25")]
        first, gap, invalid = daily_trends(rows, "observed", 3, as_of=TODAY)
        self.assertEqual(first["price"], Decimal("1.25"))
        self.assertEqual(gap["observed_sample_count"], 0)
        self.assertEqual(invalid["observed_sample_count"], 7)
        self.assertIsNone(invalid["price"])
        self.assertIsNone(gap["price"])

    def test_bounds_and_duplicate_observations(self):
        self.assertEqual(daily_trends([], "provider", 1), [])
        for source, days in (("mixed", 1), ("provider", True), ("observed", 366), ("observed", 0)):
            with self.assertRaises(ValueError):
                daily_trends([], source, days)
        row = observation(1, 1)
        for rows in ([row, row], [observation(1, 0)], [observation(1, 1, 2, 1)],
                     [dict(row, invalid_sample_count=1)], [dict(row, ask_sum=100)], [provider([1])],
                     [dict(row, market_hash_name="A"), dict(observation(2, 2), market_hash_name="B")]):
            with self.assertRaises(ValueError):
                daily_trends(rows, "observed", 1, as_of=TODAY)

    def test_reject_malformed_snapshot_and_inexact_prices(self):
        row = provider([1])
        buff = provider([2], "buff")
        for rows in ([row, row], [row, dict(buff, revision=9)], [row, provider([1, 2], "buff")],
                     [provider([1] * 31)], [dict(row, samples={TODAY.isoformat(): ["1", 1, None]})],
                     [provider([True])], [provider([1.5])], [provider(["NaN"])], [provider(["bad"])]):
            with self.assertRaises(ValueError):
                daily_trends(rows, "provider", 1, as_of=TODAY)
        with self.assertRaises(ValueError):
            daily_trends([row], "provider", 1, as_of=START)
