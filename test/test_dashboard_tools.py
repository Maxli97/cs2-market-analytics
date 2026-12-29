from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from dashboard.assistant import comparison_answer, explain_docs, price_evidence, reserve_request, retrieve_docs
from dashboard.sql_tools import HISTORY, LATEST, ROLE_CHECK, SEARCH, ReadOnlyTools, exact_amount


class Cursor:
    def __init__(self, restricted=True):
        self.calls = []
        self.restricted = restricted

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=()):
        self.calls.append((sql, params))

    def fetchone(self):
        return {"restricted": self.restricted}

    def fetchall(self):
        return [{"market_hash_name": "AK-47"}]


class Connection:
    def __init__(self, cursor):
        self.result = cursor

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def cursor(self):
        return self.result


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.cursor = Cursor()
        self.tools = ReadOnlyTools(connector=lambda: Connection(self.cursor))

    def test_search_payload_cannot_change_sql_or_become_wildcard(self):
        payload = "AK%_'; DROP TABLE core.dim_item;--"
        self.tools.search_items(payload, limit=12)
        sql, params = self.cursor.calls[-1]
        self.assertEqual(sql, SEARCH)
        self.assertNotIn(payload, sql)
        self.assertEqual(params, ("%AK\\%\\_'; DROP TABLE core.dim\\_item;--%", 12))
        self.assertEqual(self.cursor.calls[0][0], ROLE_CHECK)

    def test_non_restricted_role_refused_before_business_query(self):
        self.cursor.restricted = False
        with self.assertRaises(PermissionError):
            self.tools.latest_prices("AK-47")
        self.assertEqual(len(self.cursor.calls), 1)

    def test_history_is_published_bounded_and_uses_batch_observation(self):
        self.tools.price_history("AK-47", days=7, limit=2000)
        sql, params = self.cursor.calls[-1]
        self.assertEqual(sql, HISTORY)
        self.assertIn("b.status = 'published'", sql)
        self.assertIn("USING (batch_key)", sql)
        self.assertIsInstance(params[1], datetime)
        self.assertEqual(params[-1], 2000)
        for kwargs in ({"days": 0}, {"days": 32}, {"limit": 2001}, {"limit": True}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.tools.price_history("AK-47", **kwargs)

    def test_latest_exact_variant_is_bound(self):
        name = "StatTrak™ AK-47 | Redline (Field-Tested)"
        self.tools.latest_prices(name)
        self.assertEqual(self.cursor.calls[-1], (LATEST, (name,)))
        self.assertIn("LIMIT 5", LATEST)

    def test_exact_amount_no_float_or_nonfinite(self):
        self.assertEqual(exact_amount(Decimal("1234567890.123456789012")), "1234567890.123456789012")
        self.assertEqual(exact_amount(Decimal("0")), "0")
        self.assertEqual(exact_amount(None), "—")
        for value in (True, 1.25, Decimal("NaN"), Decimal("Infinity")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                exact_amount(value)

    def test_sql_evidence_preserves_raw_but_withholds_unusable_ask(self):
        row = {"market_code": "steam", "ask": Decimal("12.3400"), "usable_ask": None,
               "currency": "USD", "freshness_status": "unknown", "ask_state": "positive",
               "batch_id": "example", "source_updated_at": None, "observed_at": None}
        evidence = price_evidence([row])[0]
        self.assertEqual(evidence["raw_ask"], "12.3400")
        self.assertEqual(evidence["usable_ask"], "—")
        self.assertEqual(evidence["freshness_status"], "unknown")

    def test_local_retrieval_only_known_docs_and_bounded_chunks(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "docs").mkdir()
            (root / "docs/DATA_MODEL.md").write_text("Source freshness is separate from observation freshness.\n\nCurrency is preserved.", encoding="utf-8")
            (root / "secrets.txt").write_text("freshness password", encoding="utf-8")
            rows = retrieve_docs("source freshness", root=root, limit=1)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["source"], "docs/DATA_MODEL.md")
            self.assertNotIn("password", rows[0]["text"])
            self.assertEqual(retrieve_docs("unfindable", root=root), [])

    def quote(self, market, price, **changes):
        at = datetime(2026, 12, 29, 20, tzinfo=timezone.utc)
        return dict({"market_code": market, "market_hash_name": "A", "currency": "USD",
                     "ask": Decimal(price), "usable_ask": Decimal(price), "ask_state": "positive",
                     "freshness_status": "fresh", "checked_at": at, "batch_id": "b",
                     "eligible_until": at + timedelta(minutes=1), "present_in_latest_batch": True,
                     "trusted_receipt": True}, **changes)

    def test_comparison_answer_ignores_stale_cheaper_and_unknown_currency(self):
        rows = [self.quote("steam", "12.3400"),
                self.quote("buff", "1", freshness_status="stale_source"),
                self.quote("youpin", "2", currency="CNY")]
        self.assertIn("12.3400 USD", comparison_answer(rows))
        self.assertNotIn("lowest", comparison_answer(rows))
        self.assertIn("No comparable", comparison_answer(rows[1:]))
        self.assertIn("12.3400 USD on steam", comparison_answer(rows + [self.quote("csfloat", "15")]))

    def test_conflicting_or_untrusted_evidence_cannot_win(self):
        for change in ({"usable_ask": Decimal("NaN")}, {"ask": Decimal("3")},
                       {"trusted_receipt": False}, {"present_in_latest_batch": False},
                       {"eligible_until": None}, {"eligible_until": datetime(2021, 1, 1, tzinfo=timezone.utc)}):
            self.assertIn("No comparable", comparison_answer([self.quote("steam", "1", **change)]))
        row = self.quote("buff", "1")
        for other in (self.quote("buff", "2"), self.quote("steam", "2", batch_id="other"),
                      self.quote("steam", "2", market_hash_name="B")):
            self.assertIn("withheld", comparison_answer([row, other]))

    def test_ties_and_inclusive_expiry(self):
        row = self.quote("youpin", "3")
        row["eligible_until"] = row["checked_at"]
        self.assertIn("buff, youpin", comparison_answer([row, self.quote("buff", "3")]))

    def test_model_default_disabled_makes_no_call(self):
        class FailClient:
            def converse(self, **kwargs):
                raise AssertionError("Unexpected paid model request")
        with patch.dict(os.environ, {"BEDROCK_MODEL_ID": ""}):
            self.assertIsNone(explain_docs("freshness", [], client=FailClient()))

    def test_quota_is_persistent_and_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "usage.db"
            reserve_request(path, limit=1)
            with self.assertRaisesRegex(RuntimeError, "limit"):
                reserve_request(path, limit=1)

    def test_model_request_is_bounded_document_only_and_no_tools(self):
        class Client:
            def converse(inner, **kwargs):
                inner.request = kwargs
                return {"output": {"message": {"content": [{"text": "See docs/DATA_MODEL.md"}]}}}
        client = Client()
        snippets = [{"source": "docs/DATA_MODEL.md", "text": "Freshness is query-time."}]
        with patch.dict(os.environ, {"BEDROCK_MODEL_ID": "configured-model"}):
            self.assertEqual(explain_docs("freshness", snippets, client=client), "See docs/DATA_MODEL.md")
        self.assertEqual(client.request["inferenceConfig"]["maxTokens"], 500)
        self.assertNotIn("toolConfig", client.request)
        content = json.loads(client.request["messages"][0]["content"][0]["text"])
        self.assertEqual(content["documentation"][0]["source"], "docs/DATA_MODEL.md")


if __name__ == "__main__":
    unittest.main()
