"""Keep prices in the SQL answer, and use the second call for definitions only."""
from datetime import date
from decimal import Decimal
import json
from unittest import TestCase
from unittest.mock import Mock, patch

from dashboard.project_ai import ProjectAI, ProjectAIError
from dashboard.research import _focus, answer, explanation_topic
from test.test_candles import series, bar


class AnswerContractTests(TestCase):
    def setUp(self):
        self.tools = Mock()
        self.tools.candle_daily.return_value = [
            series([bar("12")] * 29 + [bar("15")], market="buff"),
            series([None] * 29 + [bar("18")], market="steam")]
        self.tools.provider_daily.return_value = []
        self.api = Mock()
        self.api.route.return_value = "price_trends"

    def test_metric_comes_first_and_missing_dates_remain_missing(self):
        for question, field, expected in (
            ("这件饰品最近7天的收盘价涨跌幅是多少？怎么计算？", "change_7d_pct", "25.00%"),
            ("这件饰品最近7天的波动率是多少？请说明计算方法。", "volatility_7d_pct", "9.45%"),
            ("这件饰品的30日移动均价是怎么计算的？缺失日期怎么处理？", "ma30", "12.1000"),
        ):
            with self.subTest(question=question):
                result = answer(question, "selected", 7, self.tools, True, project_ai=self.api, lang="zh")
                self.assertIn("BUFF163 " + expected, result["answer"])
                self.assertIn("Steam 数据不足", result["answer"])
                self.assertEqual(list(result["rows"][0])[:3], ["market_code", "price_date", field])
                self.assertEqual(result["rows"][0]["price_date"], date(2026, 1, 20))
                self.assertTrue(result["docs"])
                if field == "ma30":
                    self.assertEqual(Decimal(result["rows"][0][field]), Decimal("12.1"))

    def test_english_and_period_boundaries(self):
        result = answer("7-day price change", "test", 7, self.tools, lang="en")
        self.assertIn("BUFF163 25.00%", result["answer"])
        self.assertIn("Steam insufficient data", result["answer"])
        for question in ("AK-47 涨幅", "17天涨跌", "30-day volatility", "MA7 and MA30"):
            self.assertIsNone(_focus(question))
        self.assertEqual(_focus("一周涨幅"), "change_7d_pct")
        self.assertEqual(_focus("1 day price change"), "change_1d_pct")

    def test_explainer_only_receives_method_and_allowed_documents(self):
        api = ProjectAI()
        for tool, question, metric in (
            ("price_trends", "AK-47 收盘价 7日涨跌 24.49", "seven-day percentage change"),
            ("price_trends", "AK-47 最近7天的波动率是多少？", "volatility"),
            ("market_spread", "AK-47 跨市场价差是多少？", "relative spread"),
            ("price_trends", "AK-47 30 日移动均价", "30-day moving average"),
        ):
            topic = explanation_topic(question, tool)
            self.assertIn(metric, topic)
            doc = {"source": "docs/QUERY_GUIDE.zh.md", "text": "规则"}
            response = [{"type": "message", "content": [
                {"type": "output_text", "text": "缺少有效日期须留空。docs/QUERY_GUIDE.zh.md"}]}]
            with patch.object(api, "_request", return_value=response) as call:
                api.explain(topic, [doc], lang="zh")
                content = json.loads(call.call_args.args[0]["input"])
                self.assertEqual(content, {"question": topic, "documentation": [doc]})
                self.assertNotIn("AK-47", topic)
                self.assertNotIn("24.49", topic)

    def test_deny_disclaimers_about_unseen_sql_even_with_valid_citation(self):
        for text in ("当前没有提供 SQL 查询结果", "目前提供的资料没有这件饰品的收盘价",
                     "当前摘录未提供这件饰品连续 8 天的正价数据", "I cannot calculate this price"):
            doc = {"source": "docs/QUERY_GUIDE.zh.md", "text": "规则"}
            response = [{"type": "message", "content": [
                {"type": "output_text", "text": text + " docs/QUERY_GUIDE.zh.md"}]}]
            api = ProjectAI()
            with patch.object(api, "_request", return_value=response) as call:
                with self.assertRaises(ProjectAIError):
                    api.explain("Explain the metric", [doc])
                call.assert_called_once()
