"""Date-specific evidence survives calendar gaps and shifted rolling windows."""

from copy import deepcopy
from datetime import timedelta
from unittest import TestCase
from unittest.mock import Mock

from dashboard.candles import candle_trends, compare_daily
from dashboard.research import provider_table, trend_table
from dashboard.sql_tools import ReadOnlyTools
from dashboard.trends import daily_lineage, daily_trends
from test.test_candles import START, TODAY, bar, provider, series


def receipt(label, archive=None):
    return [label, "wire-" + label, "2026-01-22T01:02:03+00:00", archive]


def day(offset):
    return (START + timedelta(days=offset)).isoformat()


class DailyLineageTests(TestCase):
    def test_independent_receipts_for_same_date_and_market_through_both_tables(self):
        bars = series([bar("3"), None, bar("7"), bar("8")])
        native = provider(["2", "3", "4", "5"])
        bars["lineage"] = {day(3): receipt("h2", "archive2"), day(-2): receipt("h1", "archive1")}
        native["lineage"] = {day(2): receipt("n2", "new"), day(0): receipt("n1")}
        before = deepcopy((bars, native))
        points = candle_trends([bars], 4, as_of=TODAY)
        table = trend_table(compare_daily(points, [native]))
        self.assertEqual((bars, native), before)
        self.assertEqual([p["request_id"] for p in table], ["h1", "h1", "h1", "h2"])
        self.assertEqual([p["native_request_id"] for p in table], ["n1", "n1", "n2", "n2"])
        self.assertEqual(table[2]["daily_sha256"], "archive1")
        self.assertEqual(table[2]["wire_sha256"], "wire-h1")
        self.assertEqual(table[2]["native_wire_sha256"], "wire-n2")
        self.assertEqual(table[2]["native_daily_sha256"], "new")
        self.assertEqual(table[2]["close_minus_native"], "3")
        self.assertIsNone(table[1]["close"])
        native_table = provider_table([native])
        self.assertEqual([p["request_id"] for p in native_table], ["n2", "n2", "n1", "n1"])
        self.assertEqual(native_table[-1]["received_at"], receipt("n1")[2])
        self.assertIsNone(native_table[-1]["daily_sha256"])

    def test_slice_uses_earlier_key_and_keeps_markets_independent(self):
        steam = dict(provider(["2", "3", "5"]), lineage={day(0): receipt("steam")})
        buff = dict(provider(["3", "1", "4"], "buff"), lineage={day(1): receipt("buff")})
        points = daily_trends([steam, buff], "provider", 1, as_of=TODAY)
        self.assertEqual([p["request_id"] for p in points], ["buff", "steam"])
        self.assertEqual([p["raw_price"] for p in points], [4, 5])

    def test_legacy_empty_metadata_and_unknown_prefix(self):
        bars = series([None, bar("1")])
        for metadata in (None, {}):
            points = candle_trends([dict(bars, lineage=metadata)], 2, as_of=TODAY)
            for point in points:
                for field in ("request_id", "wire_sha256", "received_at", "daily_sha256"):
                    self.assertEqual(point[field], bars[field])
        bars["lineage"] = {day(1): receipt("next", "next-file")}
        first, second = candle_trends([bars], 2, as_of=TODAY)
        self.assertIsNone(first["request_id"])
        self.assertIsNone(first["daily_sha256"])
        self.assertEqual(second["request_id"], "next")

    def test_invalid_mapping_cannot_fall_back_to_newest_metadata(self):
        for changes in ([], {"bad": receipt("bad")}, {day(0): ["short"]}, {day(0): [1, 2, 3, 4]}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                daily_lineage(dict(provider(["1"]), lineage=changes))

    def test_both_readers_select_lineage_in_the_existing_bounded_query(self):
        tools = ReadOnlyTools()
        tools._query = Mock(return_value=[])
        for reader in (tools.provider_daily, tools.candle_daily):
            reader("exact")
            query, params = tools._query.call_args.args
            self.assertIn("lineage", query)
            self.assertIn("LIMIT 5", query)
            self.assertEqual(params, ("exact",))
