"""No database connection, market requests or model calls."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from itertools import repeat
import json
from unittest import TestCase
from unittest.mock import Mock

from dashboard.favorite_prices import scan_favorites
from src.openskin_bulk import MARKETS


NOW = datetime(2026, 12, 31, 14, 14, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)
ITEM = "StatTrak™ AK-47 | Redline (Field-Tested)"


def pair(hours=6, **fields):
    end = NOW - HOUR / 2
    before = end - hours * HOUR
    return {**dict(market_hash_name=ITEM, market_code="buff", hours_back=hours,
                   observed_at=end, source_updated_at=end, eligible_until=end + HOUR,
                   usable_ask=Decimal("0.0210"), previous_ask=Decimal("0.020"),
                   batch_id="latest", previous_batch_id=f"prior-{hours}",
                   previous_at=before, previous_source_updated_at=before), **fields}


def result(*rows):
    tools = Mock()
    tools._query.return_value = list(rows)
    data = scan_favorites(tools, [ITEM], NOW)
    return {r["window"]: r for r in data if r["market"] == "buff"}


class FavoritesPriceTests(TestCase):
    def test_exact_names_and_both_windows_one_statement(self):
        tools = Mock()
        tools._query.return_value = []
        names = [f"Favorite {i}" for i in range(99)] + ["a' OR 1=1 --"]
        rows = scan_favorites(tools, iter(names), NOW)
        self.assertEqual(len(rows), 1000)
        self.assertEqual(len({(r["item"], r["market"], r["window"]) for r in rows}), 1000)
        self.assertTrue(all(r["status"] == "unavailable" and r["change_pct"] is None for r in rows))
        tools._query.assert_called_once()
        sql, params = tools._query.call_args.args
        self.assertNotIn(names[-1], sql)
        self.assertEqual(params, (names, list(MARKETS)))
        self.assertEqual(sql.count("%s"), 2)
        self.assertTrue(sql.endswith("LIMIT 1000"))
        for condition in ("marts.market_prices", "q.present_in_latest_batch", "q.trusted_receipt",
                          "q.freshness_status='fresh'", "q.checked_at<=q.eligible_until",
                          "q.currency='USD'", "b.source_url=q.source_url", "b.collection_hour=to_char",
                          "b.source_mode='live'", "b.bronze_schema_version=2", "b.status='published'",
                          "h.observation_provenance='receipt'", "h.currency='USD'",
                          "q.source_freshness_seconds", "h.source_updated_at<q.source_updated_at"):
            self.assertIn(condition, sql)
        self.assertNotIn("ORDER BY abs", sql)

    def test_restricted_input_and_no_queries_when_empty(self):
        tools = Mock()
        self.assertEqual(scan_favorites(tools, [], NOW), [])
        for names in (ITEM, [None], [" "], ["bad\0"], ["a" * 301], repeat(ITEM)):
            with self.assertRaises(ValueError):
                scan_favorites(tools, names, NOW)
        with self.assertRaises(ValueError):
            scan_favorites(tools, [ITEM], NOW.replace(tzinfo=None))
        tools._query.assert_not_called()

    def test_low_price_and_small_changes_keep_decimal_receipts(self):
        data = result(pair(), pair(24, previous_ask=Decimal("0.025")))
        self.assertEqual(data["6h"]["status"], "ok")
        self.assertEqual(data["6h"]["current"], "0.0210")
        self.assertEqual(data["6h"]["previous"], "0.020")
        self.assertEqual(data["6h"]["change_pct"], 5.0)
        self.assertEqual(data["24h"]["change_pct"], -16.0)
        self.assertEqual(data["24h"]["previous_batch_id"], "prior-24")
        self.assertEqual(data["24h"]["previous_at"], (NOW - HOUR * 24.5).isoformat())
        self.assertEqual(data["6h"]["at"], (NOW - HOUR / 2).isoformat())
        self.assertEqual(result(pair(previous_ask=Decimal("0.021")))["6h"]["change_pct"], 0.0)
        json.dumps(data, allow_nan=False)

    def test_partial_prices_and_absent_items(self):
        tools = Mock()
        tools._query.return_value = [pair(previous_at=None, previous_ask=None,
                                          previous_batch_id=None, previous_source_updated_at=None), pair(24)]
        rows = scan_favorites(tools, [ITEM, ITEM, "Another item"], NOW)
        self.assertEqual(len(rows), 20)
        self.assertEqual(sum(r["status"] == "ok" for r in rows), 1)
        partial, = [r for r in rows if r["current"] and r["status"] == "unavailable"]
        self.assertEqual(partial["current"], "0.0210")
        self.assertIsNone(partial["change_pct"])
        self.assertIsNone(partial["previous"])

    def test_age_repeat_nonfinite_and_spacing_boundaries(self):
        later = pair()["observed_at"]
        earlier = later - 6 * HOUR
        for values in (dict(previous_ask=Decimal("NaN")), dict(usable_ask=Decimal("Infinity")),
                       dict(previous_ask=Decimal(0)), dict(usable_ask=Decimal("-0.1")),
                       dict(previous_source_updated_at=later), dict(observed_at=NOW - 3 * HOUR),
                       dict(source_updated_at=later + timedelta(minutes=6)),
                       dict(previous_at=earlier - timedelta(minutes=16)),
                       dict(eligible_until=NOW - timedelta(seconds=1))):
            with self.subTest(values=values):
                row = result(pair(**values))["6h"]
                self.assertEqual(row["status"], "unavailable")
                self.assertIsNone(row["change_pct"])
        self.assertEqual(result(pair(eligible_until=NOW, previous_at=earlier + HOUR / 4))["6h"]["status"], "ok")

    def test_errors_and_ambiguous_identity_never_leak_or_create_evidence(self):
        tools = Mock()
        tools._query.side_effect = TimeoutError("private detail")
        rows = scan_favorites(tools, [ITEM], NOW)
        self.assertNotIn("private detail", json.dumps(rows))
        self.assertTrue(all(r["status"] == "error" and r["current"] is None for r in rows))
        for snapshots in ([pair(), pair()], [pair(market_hash_name="unexpected")], [pair(12)]):
            self.assertEqual(result(*snapshots)["6h"]["status"], "error")
