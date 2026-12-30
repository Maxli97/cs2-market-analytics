from datetime import date, datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import Mock, patch

from dashboard.assistant import retrieve_docs
from dashboard.display import display_rows
from dashboard.project_ai import ProjectAI, TOOLS as APPROVED
from dashboard.research import TOOLS, answer, local_route
from dashboard.sql_tools import ReadOnlyTools
from test.test_localized_answers import ITEM, quote


class AnalyticsTools(TestCase):
    def test_observations_bounded_by_exclusive_utc_cutoff(self):
        tools = ReadOnlyTools()
        tools._query = Mock(return_value=[])
        today = date(2025, 2, 1)
        tools.trend_observations(ITEM, 365, today)
        sql, args = tools._query.call_args.args
        self.assertEqual(args, (ITEM, today - timedelta(days=394), today))
        self.assertIn("ask_sum", sql)
        self.assertIn("price_date < %s", sql)
        self.assertIn("LIMIT 1970", sql)
        self.assertNotIn(ITEM, sql)
        for n in (366, 0, True, 1.5):
            with self.assertRaises(ValueError):
                tools.trend_observations(ITEM, n, today)
        for cutoff in (date.max, "2025-01-01", None):
            with self.assertRaises(ValueError):
                tools.trend_observations(ITEM, 30, cutoff)
        tools._query.assert_called_once()

    def test_routes_and_docs(self):
        self.assertEqual(set(TOOLS), APPROVED)
        for query, expected in (("7 日波动率", "price_trends"), ("moving average", "price_trends"),
                                ("采集均价趋势", "observed_trends"), ("observed volatility", "observed_trends"),
                                ("跨市场价差", "market_spread"), ("spread", "market_spread")):
            self.assertEqual(local_route(query), expected)
        self.assertIn("样本标准差", retrieve_docs("7 日波动率", lang="zh")[0]["text"])
        self.assertEqual(retrieve_docs("volatility")[0]["source"], "docs/ANALYTICS.md")

    def test_model_selects_trend_without_arguments_and_never_supplies_numbers(self):
        tool = Mock(spec=ReadOnlyTools)
        start = date(2025, 1, 1)
        daily = dict(market_code="buff", first_day=start, last_day=start + timedelta(days=7),
                     revision=42, request_id="snapshot")
        tool.candle_daily.return_value = [dict(
            daily, daily_sha256="archive", samples={
                (start + timedelta(days=i)).isoformat(): dict.fromkeys(
                    ["open", "high", "low", "close", "mean", "sum"], str(i + 1)) | {"hours": 1, "valid": 1}
                for i in range(8)})]
        tool.provider_daily.return_value = [dict(daily, samples={"2025-01-08": ["6", None, None]})]
        model = ProjectAI()
        call = {"type": "function_call", "name": "price_trends", "arguments": "{}"}
        with patch.object(model, "_request", return_value=[call]) as request:
            result = answer("trend", ITEM, 31, tool, True, project_ai=model, lang="zh")
            self.assertEqual(request.call_count, 1)
            self.assertNotIn(ITEM, str(request.call_args))
        tool.provider_daily.assert_called_once_with(ITEM)
        tool.candle_daily.assert_called_once_with(ITEM)
        row, = result["rows"]
        self.assertEqual(row["close"], "8")
        self.assertEqual(row["close_minus_native"], "2")
        self.assertEqual(row["price_date"], date(2025, 1, 8))
        self.assertEqual(row["change_7d_pct"], "700.00%")
        self.assertEqual(row["ma7"], "5")
        self.assertIn("2025-01-08", result["answer"])
        self.assertEqual(row["request_id"], "snapshot")

    def test_observed_and_provider_never_mix(self):
        tools = Mock(spec=ReadOnlyTools)
        tools.trend_observations.return_value = []
        result = answer("采集卖价趋势", ITEM, 7, tools, lang="zh")
        self.assertFalse(result["rows"])
        tools.provider_daily.assert_not_called()
        self.assertEqual(tools.trend_observations.call_args.args[:2], (ITEM, 1))

    def test_spread_rejects_expired_quote_and_preserves_ties(self):
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        tools = Mock(spec=ReadOnlyTools)
        rows = [quote(code, value, observed_at=now, source_updated_at=now)
                for code, value in (("steam", "2.00"), ("buff", "3.00"), ("csfloat", "2.0"))]
        tools.latest_prices.return_value = rows
        result = answer("价差", ITEM, 7, tools, lang="zh")
        self.assertIn("50.00%", result["answer"])
        row, = display_rows(result["rows"], "zh")
        self.assertEqual(row["最低价市场"], "CSFloat、Steam")
        self.assertEqual(row["价差（USD）"], "1.00")
        tools.latest_prices.return_value = [rows[0], dict(rows[1], eligible_until=now)]
        result = answer("spread", ITEM, 7, tools)
        self.assertIn("No verifiable spread", result["answer"])
        self.assertNotIn("spread_pct", result["rows"][0])
