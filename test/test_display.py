"""Tests for the final presentation step. SQL/tool objects stay untouched."""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import unittest

from dashboard.assistant import price_evidence
from dashboard.display import display_rows, error_label, market_label, status_label, timestamp, tool_label
from dashboard.research import TOOLS, daily_table, provider_table


class DisplayTests(unittest.TestCase):
    def setUp(self):
        self.collected = datetime(2026, 12, 30, 0, 5, 7, 1234, tzinfo=timezone(timedelta(hours=8)))
        self.utc = "2026-12-29 16:05:07.001234 UTC"

    def test_market_evidence_is_a_copy_in_each_language(self):
        evidence = price_evidence([dict(
            market_code="youpin", currency="USD", ask=Decimal("12.30000000000000000001"),
            ask_state="positive", usable_ask=None, freshness_status="stale_source",
            observed_at=self.collected, source_updated_at=None,
            checked_at=self.collected, eligible_until=None, batch_id="fresh")])
        original = deepcopy(evidence)
        zh, = display_rows(evidence, "zh")
        en, = display_rows(evidence, "en")
        self.assertEqual(zh["市场"], "悠悠有品")
        self.assertEqual(en["Market"], "YouPin")
        self.assertEqual(zh["原始卖价"], "12.30000000000000000001")
        self.assertEqual(zh["可比卖价"], "—")
        self.assertEqual(zh["报价时效"], "来源报价已过期")
        self.assertEqual(zh["批次编号"], "fresh")
        self.assertEqual(en["Collected at (UTC)"], self.utc)
        self.assertEqual(zh["来源更新时间（UTC）"], "未提供")
        self.assertEqual(en["Source updated at (UTC)"], "Not supplied")
        self.assertTrue(zh.keys().isdisjoint(original[0]))
        self.assertTrue(en.keys().isdisjoint(original[0]))
        self.assertEqual(evidence, original)

    def test_hourly_ask_states_are_distinct_and_item_names_are_opaque(self):
        states = ["missing", "null", "zero", "negative", "positive"]
        asks = ["—", "—", "0", "-3.10", "12.0000"]
        items = [dict(market_hash_name="StatTrak™ AK-47 | Bloodsport (Factory New)",
                      observed_at=self.collected, source_updated_at=None, market_code="buff",
                      currency="USD", ask=ask, ask_state=state, batch_id=state)
                 for state, ask in zip(states, asks)]
        zh = display_rows(items, "zh")
        self.assertEqual(len({row["卖价状态"] for row in zh}), len(states))
        self.assertEqual([row["卖价"] for row in zh], asks)
        self.assertEqual([row["批次编号"] for row in zh], states)
        self.assertEqual(zh[0]["商品原名"], items[0]["market_hash_name"])
        self.assertEqual(zh[0]["市场"], "BUFF163")
        self.assertEqual(zh[0]["采集时间（UTC）"], self.utc)
        self.assertEqual(zh[0]["币种"], "USD")

    def test_daily_table_preserves_valid_sample_count_and_exact_amount(self):
        rows = daily_table([dict(
            price_date=date(2026, 12, 29), market_code="csfloat", observed_sample_count=4,
            valid_sample_count=1, missing_sample_count=3, invalid_sample_count=0,
            mean_observed_ask=Decimal("2.3400"), min_observed_ask=Decimal("2.3400"),
            max_observed_ask=Decimal("2.3400"), first_observed_ask=Decimal("2.3400"),
            last_observed_ask=Decimal("2.3400"), first_observed_at=self.collected,
            last_observed_at=self.collected)])
        zh, = display_rows(rows, "zh")
        self.assertTrue(zh.keys().isdisjoint(rows[0]))
        self.assertEqual(len(zh), len(rows[0]))
        self.assertEqual(zh["统计日期（UTC）"], rows[0]["price_date"])
        self.assertEqual(zh["平均卖价（USD）"], "2.3400")
        self.assertEqual(zh["有效样本数"], 1)
        self.assertEqual(zh["无效样本数"], 0)
        self.assertEqual(zh["最后采集时间（UTC）"], self.utc)

    def test_provider_gaps_and_volumes_keep_their_meaning(self):
        rows = provider_table([dict(
            first_day=date(2026, 12, 1), last_day=date(2026, 12, 2), market_code="skinport",
            samples={"2026-12-02": ["0.00", 0, 5]}, received_at=self.collected,
            request_id="unknown", wire_sha256="a" * 64)])
        first, gap = display_rows(rows, "zh")
        self.assertTrue(first.keys().isdisjoint(rows[0]))
        self.assertEqual(first["OpenSkin 历史价格（USD）"], "0.00")
        self.assertEqual(first["来源 volume（仅 Steam 确认为成交量）"], 0)
        self.assertEqual(first["滚动 24 小时交易量"], 5)
        self.assertEqual(first["请求编号"], "unknown")
        self.assertIn("a" * 64, first.values())
        self.assertEqual(first["接收时间（UTC）"], self.utc)
        self.assertEqual(gap["OpenSkin 历史价格（USD）"], "—")
        self.assertIsNone(gap["来源 volume（仅 Steam 确认为成交量）"])

    def test_all_known_status_and_route_labels_have_translations(self):
        for status in ("fresh", "unknown", "unverified_observation", "absent_latest_batch",
                       "unavailable", "unsupported_currency", "future_timestamp",
                       "stale_observation", "stale_source"):
            self.assertNotEqual(status_label(status, "zh"), status)
            self.assertNotIn("_", status_label(status, "en"))
        for code in (*TOOLS, "OpenAI tool selection", "Bedrock tool selection",
                     "local rules", "local fallback"):
            self.assertNotEqual(tool_label(code, "zh"), code)
            self.assertNotIn("_", tool_label(code, "en"))
        self.assertEqual(market_label("steam", "zh"), "Steam")
        self.assertEqual(market_label("future_market", "zh"), "future_market")
        self.assertEqual(error_label("private exception", "zh"), "未知错误")
        self.assertNotIn("_", error_label("budget_or_pause", "en"))

    def test_missing_and_future_fields_and_untrusted_times(self):
        self.assertEqual(display_rows([], "en"), [])
        self.assertEqual(display_rows([{"other": "unknown", "unrelated_at": "None"}], "zh"),
                         [{"other": "unknown", "unrelated_at": "None"}])
        self.assertEqual(timestamp(None, "zh"), "未提供")
        self.assertEqual(timestamp("2026-12-29T16:05:07.001234Z", "en"), self.utc)
        self.assertEqual(timestamp("bad value", "en"), "bad value")
        self.assertNotIn("UTC", timestamp(datetime(2026, 1, 1), "zh"))


if __name__ == "__main__":
    unittest.main()
