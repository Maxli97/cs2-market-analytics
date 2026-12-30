"""Offline checks of close-based analytics and independent native comparisons."""

from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest import TestCase

from dashboard.candles import candle_trends, compare_daily


DAY = timedelta(days=1)
START = date(2025, 12, 22)
TODAY = START + 30 * DAY


def bar(price):
    if price is None:
        return dict(hours=3, valid=0, open=None, high=None, low=None, close=None, mean=None, sum="0")
    return dict(hours=1, valid=1, open=price, high=price, low=price, close=price, mean=price, sum=price)


def series(bars, market="steam"):
    return dict(market_code=market, first_day=START, last_day=START + (len(bars) - 1) * DAY,
                revision=8, request_id="hours-" + market, daily_sha256="a" * 64,
                wire_sha256="b" * 64, received_at=datetime(2026, 1, 22, tzinfo=timezone.utc),
                samples={(START + i * DAY).isoformat(): b for i, b in enumerate(bars) if b is not None})


def provider(prices, market="steam", start=START):
    return dict(market_code=market, first_day=start, last_day=start + (len(prices) - 1) * DAY,
                revision=3, request_id="native-" + market, wire_sha256="c" * 64,
                samples={(start + i * DAY).isoformat(): [price, None, 0]
                         for i, price in enumerate(prices) if price is not None})


class CandleTests(TestCase):
    def test_close_not_mean_or_hour_weight_drives_all_indicators(self):
        last = dict(hours=24, valid=4, open="11", high="25", low="8", close="20",
                    mean="16", sum="64")
        row = series([bar("10")] * 29 + [last])
        before = deepcopy(row)
        point, = candle_trends([row], 1, as_of=TODAY)
        self.assertEqual(row, before)
        self.assertEqual(point["source"], "candles")
        self.assertEqual(point["price_date"], TODAY - DAY)
        self.assertEqual(point["price"], point["close"])
        self.assertEqual(point["raw_price"], point["close"])
        for field in ("open", "high", "low", "close", "mean"):
            self.assertIsInstance(point[field], Decimal)
            self.assertEqual(point[field], Decimal(last[field]))
        for field in ("hours", "valid"):
            self.assertEqual(point[field], last[field])
        for field in ("daily_sha256", "request_id", "wire_sha256", "received_at", "revision"):
            self.assertEqual(point[field], row[field])
        self.assertEqual(point["ma7"], Decimal(80) / 7)
        self.assertEqual(point["ma30"], Decimal(310) / 30)
        self.assertEqual(point["change_1d_pct"], Decimal(100))
        self.assertEqual(point["change_7d_pct"], Decimal(100))
        self.assertAlmostEqual(point["volatility_7d_pct"], (Decimal(10000) / 7).sqrt(), places=24)

    def test_missing_and_invalid_hours_remain_distinct_and_break_trends(self):
        row = series([bar("20"), None, bar(None)] + [bar("10")] * 5)
        points = candle_trends([row], 30, as_of=TODAY)
        self.assertEqual(len(points), 8)
        self.assertEqual([p["hours"] for p in points[:4]], [1, 0, 3, 1])
        for point in points[1:3]:
            self.assertEqual(point["valid"], 0)
            self.assertEqual(point["daily_sha256"], row["daily_sha256"])
            for field in ("open", "high", "low", "close", "mean", "price", "raw_price"):
                self.assertIsNone(point[field])
        self.assertNotEqual(points[0]["segment"], points[3]["segment"])
        self.assertIsNone(points[3]["change_1d_pct"])
        self.assertIsNone(points[-1]["ma7"])
        self.assertIsNone(points[-1]["volatility_7d_pct"])
        self.assertEqual(points[-1]["change_7d_pct"], -50)

    def test_rejects_bad_values_counts_and_inconsistent_ohlc(self):
        for change in (dict(hours=25), dict(hours=True), dict(valid=2), dict(valid=0),
                       dict(open="0"), dict(high="2"), dict(mean="3"), dict(sum="4"),
                       dict(close=1.0), dict(close="bad"), dict(low="NaN")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                candle_trends([series([{**bar("1"), **change}])], 1, as_of=TODAY)

    def test_calendar_revision_and_item_guards_apply_to_candles(self):
        row = series([bar("1")])
        other = series([bar("2")], "buff")
        self.assertEqual(candle_trends([], 30), [])
        for rows in ([row, row], [row, dict(other, revision=2)],
                     [row, dict(other, market_hash_name="different")],
                     [dict(row, samples={"2024-01-01": bar(None)})], [dict(row, daily_sha256=None)]):
            with self.assertRaises(ValueError):
                candle_trends(rows, 1, as_of=TODAY)
        with self.assertRaises(ValueError):
            candle_trends([row], 1, as_of=START)

    def test_comparison_only_matches_same_market_and_exact_date_without_replacement(self):
        points = candle_trends([series([bar("4"), bar("5"), None, bar("7"), bar("8")]),
                                series([bar("9")] * 5, "buff")], 5, as_of=TODAY)
        before = deepcopy(points)
        rows = [provider(["6", "1", "0", "-1", "2"], start=START + DAY)]
        compared = compare_daily(points, rows)
        self.assertEqual(points, before)
        self.assertEqual(len(compared), len(points))
        for record, original in zip(compared, points):
            self.assertEqual({k: record[k] for k in original}, original)
        self.assertTrue(all(p["native_price"] is None for p in compared[:5]))
        steam = compared[5:]
        self.assertEqual([p["native_price"] for p in steam], [None, Decimal(6), Decimal(1), None, None])
        self.assertEqual([p["native_revision"] for p in steam], [None, 3, 3, None, None])
        self.assertEqual([p["close_minus_native"] for p in steam], [None, Decimal(-1), None, None, None])
        self.assertIsNone(steam[2]["price"])

    def test_empty_comparison_and_exact_decimal_difference(self):
        value = "1.0000000000000000000000000000001"
        row = dict(series([bar(value)]), market_hash_name="A")
        points = candle_trends([row], 1, as_of=TODAY)
        point, = compare_daily(points, [])
        self.assertEqual(point["price"], Decimal(value))
        for field in ("native_price", "close_minus_native", "native_revision"):
            self.assertIsNone(point[field])
        point, = compare_daily(points, [provider(["0.5"])])
        self.assertEqual(point["close_minus_native"], Decimal("0.5000000000000000000000000000001"))
        with self.assertRaises(ValueError):
            compare_daily(points, [dict(provider(["1"]), market_hash_name="B")])
