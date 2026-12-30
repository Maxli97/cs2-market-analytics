"""Chart fixtures cover gaps, doji and independent native evidence."""
from unittest import TestCase
from unittest.mock import Mock

from dashboard.candle_chart import candle_chart
from dashboard.candles import candle_trends, compare_daily
from dashboard.research import local_route, trend_table
from dashboard.sql_tools import ReadOnlyTools
from test.test_candles import bar, provider, series, TODAY


class ChartTests(TestCase):
    def test_fixed_utc_axis_no_filled_price_and_exact_tooltips(self):
        rising = dict(open="2", low="2", high="5", close="5", valid=2, hours=2, mean="3.5", sum="7")
        falling = dict(rising, open="5", close="2")
        daily = candle_trends([series([rising, falling, None, bar("123.456789101112")])], 4, as_of=TODAY)
        matched = compare_daily(daily, [provider(["4", None, "2", "130"])])
        data, spec = candle_chart(matched, "zh")
        self.assertEqual(len(spec["encoding"]["x"]["scale"]["domain"]), 4)
        self.assertEqual([r["direction"] for r in data], ["up", "down", "flat", "flat"])
        self.assertIsNone(data[2]["close"])
        self.assertEqual(data[2]["native_price"], 2)
        self.assertIsNone(data[2]["close_minus_native"])
        self.assertEqual(data[3]["close_text"], "123.456789101112")
        self.assertEqual(data[3]["coverage"], "1 / 24")
        self.assertEqual(trend_table(matched)[0]["close_minus_native"], "1")
        data, spec = candle_chart(matched, "en", native=False)
        self.assertNotIn("native_price", data[0])
        self.assertFalse(any("diamond" in str(layer) for layer in spec["layer"]))

    def test_default_queries_and_exact_parameter_binding(self):
        for question in ("日线", "K 线图", "收盘价", "candlestick", "daily close"):
            self.assertEqual(local_route(question), "price_trends")
        self.assertEqual(local_route("原生日线"), "provider_daily")
        reader = ReadOnlyTools()
        reader._query = Mock(return_value=[])
        name = "AK-47 | 'Variant'"
        reader.candle_daily(name)
        sql, params = reader._query.call_args.args
        self.assertNotIn(name, sql)
        self.assertIn("marts.candle_daily", sql)
        self.assertIn("LIMIT 5", sql)
        self.assertEqual(params, (name,))

    def test_single_thirty_day_average_keeps_its_legend_color(self):
        daily = candle_trends([series([bar("10")] * 29 + [bar("11")])], 30, as_of=TODAY)
        data, spec = candle_chart(daily, "zh", native=False)
        self.assertEqual(sum(d["ma30"] is not None for d in data), 1)
        self.assertEqual(data[-1]["ma30_text"], "10.0333")
        self.assertEqual(data[-1]["close_text"], "11")
        averages = [layer["mark"] for layer in spec["layer"] if layer["mark"]["type"] == "line"]
        self.assertEqual([mark["point"]["fill"] for mark in averages], ["#66ADFF", "#BA98FF"])
