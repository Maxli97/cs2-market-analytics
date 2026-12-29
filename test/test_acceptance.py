from datetime import datetime, date, timezone
from unittest import TestCase
from unittest.mock import Mock, patch
import os

from dashboard.research import answer, model_route, provider_table
from dashboard.sql_tools import ReadOnlyTools
from src.retention import eligible, ledger
from src.sync_bronze import restore_stage
from test.test_sync_bronze import FakeS3


class AcceptanceTests(TestCase):
    def test_retention_complete_days(self):
        now = datetime(2026, 12, 31, 22, tzinfo=timezone.utc)
        self.assertFalse(eligible(date(2026, 12, 1), now))
        self.assertTrue(eligible(date(2026, 11, 30), now))
        with self.assertRaises(ValueError):
            eligible(date.today(), datetime.now())

    def test_gap_and_corrupt_source_block_audit(self):
        db = Mock()
        db.execute.return_value.fetchall.return_value = []
        with self.assertRaises(ValueError):
            ledger(db, date(2026, 1, 1))
        hour = "20260101T000000Z"
        s3 = FakeS3([hour])
        s3.objects[f"openskin/prices/{hour}/prices.json.gz"] = b"wrong"
        with self.assertRaises(ValueError), restore_stage(s3, "bucket", hour):
            self.fail("Unexpected restore")

    def test_staging_is_isolated(self):
        hour = "20260101T000000Z"
        with restore_stage(FakeS3([hour]), "bucket", hour) as (path, evidence):
            self.assertEqual(evidence["row_count"], 5)
            self.assertTrue(path.is_dir())
        self.assertFalse(path.exists())

    def test_bound_selection(self):
        tools = ReadOnlyTools()
        tools._query = Mock(return_value=[])
        for value in (True, 367, 0):
            with self.assertRaises(ValueError):
                tools.daily_prices("A", value)
        tools.provider_daily("name'; --")
        query, params = tools._query.call_args.args
        self.assertNotIn(params[0], query)
        self.assertIn("LIMIT 5", query)

    def test_series_gaps(self):
        result = provider_table([dict(first_day=date(2026, 1, 1), last_day=date(2026, 1, 2),
            market_code="steam", samples={"2026-01-01": ["0", 0, None]},
            received_at=None, request_id="r", wire_sha256="h")])
        self.assertEqual([row["provider_price_usd"] for row in result], ["—", "0"])

    @patch.dict(os.environ, BEDROCK_MODEL_ID="mock")
    def test_only_allowlisted_no_argument_tool(self):
        client, tools = Mock(), Mock()
        call = {"name": "daily_prices", "input": {}}
        client.converse.return_value = {"output": {"message": {"content": [{"toolUse": call}]}}}
        tools.daily_prices.return_value = [{"valid_sample_count": 1, "observed_sample_count": 2}]
        result = answer("Ask?", "exact", 7, tools, True, client)
        self.assertIn("1 valid", result["answer"])
        tools.daily_prices.assert_called_once_with("exact", 7)
        for bad in ({"name": "run_sql"}, {"name": "daily_prices", "input": {"days": 10000}}):
            call.update(bad)
            with self.assertRaises(ValueError):
                model_route("Ask?", client)
        tools.latest_prices.return_value = []
        self.assertEqual(answer("latest", "A", 1, tools, True, client)["routing"], "local fallback")

    def test_local_does_not_call_provider(self):
        tools, client = Mock(), Mock()
        tools.provider_daily.return_value = []
        result = answer("供应商历史回填", "A", 1, tools, False, client)
        self.assertEqual(result["tool"], "provider_daily")
        client.converse.assert_not_called()
