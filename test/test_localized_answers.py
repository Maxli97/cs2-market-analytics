"""Presentation language must not affect query scope, data or billing decisions."""
from copy import deepcopy
from datetime import date, datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from dashboard.assistant import comparison_answer, retrieve_docs
from dashboard.budget import BudgetUnavailable
from dashboard.project_ai import ProjectAI, ProjectAIError
from dashboard.research import answer


ITEM = "StatTrak™ AK-47 | Redline (Field-Tested)"


def quote(market, amount, **changes):
    now = datetime(2026, 12, 29, 14, tzinfo=timezone.utc)
    return dict({"market_code": market, "market_hash_name": ITEM, "currency": "USD",
                 "usable_ask": Decimal(amount), "ask": Decimal(amount), "ask_state": "positive",
                 "freshness_status": "fresh", "checked_at": now, "eligible_until": now,
                 "present_in_latest_batch": True, "trusted_receipt": True, "batch_id": "abc"},
                **changes)


class LocalizedAnswers(unittest.TestCase):
    def test_chinese_only_evidence_for_selected_language(self):
        tools = Mock()
        tools.latest_prices.return_value = [quote("steam", "1")]
        question = "How do source freshness and collection timestamps differ?"
        result = answer(question, ITEM, 7, tools, lang="zh")
        docs = result["docs"]
        self.assertEqual({d["source"] for d in docs}, {"docs/QUERY_GUIDE.zh.md"})
        self.assertTrue(all(0 < len(d["text"]) <= 1800 for d in docs))
        self.assertIn("来源时间与采集时间", docs[0]["text"])
        self.assertFalse(any(".md" in d["text"] for d in docs))
        self.assertTrue(all(d["source"] != "docs/QUERY_GUIDE.zh.md" for d in retrieve_docs(question)))
        with TemporaryDirectory() as folder:
            Path(folder, "README.md").write_text("freshness", encoding="utf-8")
            self.assertEqual(retrieve_docs(question, root=folder, lang="zh"), [])

    def test_chinese_policy_and_metric_evidence(self):
        question = "Steam 和 Skinport 报价时效上限是多少？只有一个市场合格可以比价吗？"
        policy = retrieve_docs(question, lang="zh")[0]["text"]
        for term in ("70 分钟", "90 分钟", "120 分钟", "7 小时", "2 小时", "至少有 2 个"):
            self.assertIn(term, policy)
        for query, expected in (("日均价怎么算", "有效样本数"),
                                ("OpenSkin 历史日线", "volume_24h"),
                                ("如何回放补数", "重复导入"),
                                ("数据库的表", "core.price_latest")):
            with self.subTest(question=query):
                self.assertIn(expected, retrieve_docs(query, lang="zh")[0]["text"])

    def test_chinese_guide_is_an_allowed_citation(self):
        api = ProjectAI()
        docs = retrieve_docs("采集时间", lang="zh")
        reply = "详见 docs/QUERY_GUIDE.zh.md"
        block = {"type": "message", "content": [{"type": "output_text", "text": reply}]}
        with patch.object(api, "_request", return_value=[block]):
            self.assertEqual(api.explain("采集时间", docs, lang="zh"), reply)

    def test_comparison_preserves_precision_ties_and_scope(self):
        a = quote("steam", "12.3400")
        b = quote("csfloat", "12.3400")
        old = quote("skinport", "0.01", freshness_status="stale_source")
        self.assertIn("没有符合", comparison_answer([old], "zh"))
        self.assertNotIn("最低", comparison_answer([a, old], "zh"))
        self.assertIn("不一致", comparison_answer([a, dict(b, batch_id="other")], "zh"))
        message = comparison_answer([a, b, old], "zh")
        for text in ("Steam", "CSFloat", "并列", "12.3400 美元"):
            self.assertIn(text, message)
        self.assertNotIn("0.01", message)
        self.assertEqual(comparison_answer([a, b]), comparison_answer([a, b], "en"))
        self.assertIn("12.3400 USD", comparison_answer([a, b], "en"))

    def test_localized_fallback_preserves_exact_variant_and_raw_evidence(self):
        tools, api = Mock(), Mock()
        original = [quote("steam", "89.00001")]
        tools.latest_prices.return_value = deepcopy(original)
        api.route.side_effect = BudgetUnavailable("no budget")
        result = answer("最新报价", ITEM, 7, tools, True, project_ai=api, lang="zh")
        tools.latest_prices.assert_called_once_with(ITEM)
        self.assertEqual(result["routing"], "local fallback")
        self.assertEqual(result["model_error"], "budget_or_pause")
        self.assertIn("89.00001 美元", result["answer"])
        self.assertEqual(result["rows"][0]["market"], "steam")
        self.assertEqual(tools.latest_prices.return_value, original)
        api.explain.assert_not_called()

    def test_selected_language_is_independent_of_question_language(self):
        tools = Mock()
        tools.daily_prices.return_value = [{"valid_sample_count": 55, "observed_sample_count": 73}]
        result = answer("daily average", ITEM, 14, tools, lang="zh")
        tools.daily_prices.assert_called_once_with(ITEM, 14)
        self.assertEqual(result["tool"], "daily_prices")
        self.assertIn("73 条记录", result["answer"])
        self.assertIn("55 条", result["answer"])
        self.assertIn("55 valid", answer("日均价", ITEM, 14, tools, lang="en")["answer"])
        tools.daily_prices.return_value = []
        self.assertEqual(answer("日均价", ITEM, 14, tools, lang="zh")["answer"], "没有匹配的数据库记录。")

    def test_provider_gaps_keep_zero_and_remain_independent_of_window(self):
        tools = Mock()
        tools.provider_daily.return_value = [
            dict(first_day=date(2026, 1, 1), last_day=date(2026, 1, 2), market_code="steam",
                 samples={"2026-01-01": ["0", 0, None]}, received_at=None,
                 request_id="r", wire_sha256="h")]
        result = answer("OpenSkin 历史日线", ITEM, 365, tools, lang="zh")
        tools.provider_daily.assert_called_once_with(ITEM)
        self.assertIn("2 条", result["answer"])
        self.assertIn("1 条", result["answer"])
        self.assertEqual([row["provider_price_usd"] for row in result["rows"]], ["—", "0"])

    def test_model_language_and_citations_are_bounded(self):
        api = ProjectAI()
        docs = [{"source": "docs/FRESHNESS.md", "text": "The source timestamp."}]
        block = {"type": "message", "content": [{"type": "output_text", "text": "docs/FRESHNESS.md"}]}
        with patch.object(api, "_request", return_value=[block]) as request:
            for language, expected in (("zh", "Simplified Chinese"), ("en", "English"), (None, "user's language")):
                api.explain("时效", docs, lang=language)
                payload = request.call_args.args[0]
                self.assertIn(expected, payload["instructions"])
                self.assertIn("Never translate item names", payload["instructions"])
                self.assertEqual(json.loads(payload["input"])["documentation"], docs)
            with self.assertRaises(ValueError):
                api.explain("时效", docs, lang="unexpected instructions")
            self.assertEqual(request.call_count, 3)
            block["content"][0]["text"] = "错误引用 docs/UNRETRIEVED.md"
            with self.assertRaises(ProjectAIError):
                api.explain("时效", docs, lang="zh")
