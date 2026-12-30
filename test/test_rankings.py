from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import unittest
from unittest.mock import MagicMock, Mock

from dashboard.rankings import compare_markets, eligible_quotes, rankings
from dashboard.sql_tools import ReadOnlyTools, ROLE_CHECK
from src.openskin_bulk import MARKETS
from test.host_rankings import _check_history


class RankingTests(unittest.TestCase):
    def setUp(self):
        self.tools = Mock(spec=ReadOnlyTools)
        self.tools._query.return_value = [{"market_hash_name": "A"}]

    def query(self, kind, **kwargs):
        result = rankings(self.tools, kind, **kwargs)
        self.assertEqual(result, [{"market_hash_name": "A"}])
        sql, params = self.tools._query.call_args.args
        self.assertEqual(sql.count("%s"), len(params))
        self.assertEqual(sql.count("LIMIT %s"), 1)
        if kind in ("cheapest", "spread"):
            self.assertTrue(sql.endswith("LIMIT %s"))
        return sql, params

    def test_live_uses_latest_eligible_variant_and_filters_after_finding_minimum(self):
        for kind, order in (("cheapest", "low_ask ASC"), ("spread", "spread_pct DESC")):
            with self.subTest(kind=kind):
                sql, params = self.query(kind, min_price="1.000000000001")
                self.assertEqual(params, ("%%", Decimal("1.000000000001"), 20))
                self.assertIn("FROM marts.market_prices", sql)
                self.assertIn("source_mode = 'live'", sql)
                self.assertIn("ORDER BY observed_at DESC, batch_id DESC LIMIT 1", sql)
                self.assertIn("WHERE usable_ask > 0", sql)
                self.assertIn("PARTITION BY item_id", sql)
                self.assertIn("WHERE low_ask >= %s", sql)
                self.assertIn("HAVING count(DISTINCT market_code) >= 2", sql)
                self.assertIn("100 * (high_ask - low_ask) / low_ask", sql)
                self.assertIn(f"ORDER BY {order}, market_hash_name LIMIT", sql)
                self.assertNotIn("provider_daily", sql)
                self.assertNotIn("candle_daily", sql)

    def test_candles_use_exact_dates_positive_closes_coverage_and_signed_direction(self):
        for kind, sign, order in (("gainers", ">", "DESC"), ("losers", "<", "ASC")):
            for days in (1, 7, 14):
                with self.subTest(kind=kind, days=days):
                    sql, params = self.query(kind, days=days, market="steam", min_price=2, limit=1)
                    self.assertEqual(params, (days, ["steam"], "%%", Decimal("2"), 1))
                    self.assertIn("FROM marts.candle_daily", sql)
                    self.assertIn("last_day - %s::integer AS start_date, last_day AS end_date", sql)
                    self.assertIn("start_date >= first_day", sql)
                    self.assertIn("end_date < (statement_timestamp() AT TIME ZONE 'UTC')::date", sql)
                    self.assertIn("wire_sha256, daily_sha256", sql)
                    for key, alias in (("start", "a"), ("end", "b")):
                        self.assertIn(f"jsonb_to_record(samples -> to_char({key}_date, 'YYYY-MM-DD'))", sql)
                        self.assertIn(f"{alias}.close AS {key}_price", sql)
                        self.assertIn(f"{alias}.valid AS {key}_valid_hours", sql)
                        self.assertIn(f"{alias}.hours AS {key}_hours", sql)
                        self.assertIn(f"{key}_valid_hours BETWEEN 1 AND {key}_hours AND {key}_hours <= 24", sql)
                    self.assertIn("start_price > 0 AND end_price > 0", sql)
                    self.assertIn("start_price < 'Infinity'::numeric AND end_price < 'Infinity'::numeric", sql)
                    self.assertIn(f"start_price >= %s AND end_price {sign} start_price", sql)
                    self.assertIn("100 * (end_price - start_price) / start_price", sql)
                    self.assertIn(f"ORDER BY change_pct {order}, market_hash_name, market_code", sql)
                    for forbidden in ("provider_daily", "market_prices", "COALESCE", "jsonb_each",
                                      "generate_series"):
                        self.assertNotIn(forbidden, sql)
                    before, after = sql.split("LIMIT %s")
                    self.assertIn("ranked AS MATERIALIZED", before)
                    self.assertNotIn("lineage", before)
                    self.assertIn("JOIN LATERAL", after)
                    self.assertIn("d.market_hash_name = r.market_hash_name", after)
                    self.assertIn("d.market_code = r.market_code", after)
                    self.assertIn("d.revision = r.revision", after)
                    self.assertIn("LIMIT 1", after)
                    for index, field in enumerate(("request_id", "wire_sha256")):
                        self.assertIn(f"src.lineage = '{{}}'::jsonb THEN r.{field}", after)
                        self.assertIn(f"to_char(r.start_date, 'YYYY-MM-DD') ->> {index} END AS start_{field}", after)
                    self.assertTrue(after.endswith(f"ORDER BY r.change_pct {order}, r.market_hash_name, r.market_code"))
        _, params = self.query("gainers")
        self.assertEqual(params[:2], (7, list(MARKETS)))

    def test_host_verification_compares_hourly_closes_and_exact_coverage(self):
        tools = Mock()
        first, last = date(2020, 1, 1), date(2020, 1, 8)
        lineage = dict(market_code="steam", revision=2, request_id="r", daily_sha256="d",
                       wire_sha256="w", received_at=datetime(2020, 1, 9, tzinfo=timezone.utc))
        bars = {
            first.isoformat(): dict(open="2", close="2.00", valid=1, hours=3),
            last.isoformat(): dict(open="5", close="3.00", valid=23, hours=24),
        }
        tools.candle_daily.return_value = [dict(**lineage, first_day=first, last_day=last, samples=bars)]
        row = dict(**lineage, market_hash_name="A", start_date=first, end_date=last,
                   start_request_id="r", start_wire_sha256="w",
                   start_price=Decimal("2"), end_price=Decimal("3"), change_usd=Decimal("1"),
                   change_pct=Decimal("50"), start_valid_hours=1, start_hours=3,
                   end_valid_hours=23, end_hours=24)
        self.assertTrue(_check_history(tools, row))
        tools.candle_daily.assert_called_once_with("A")
        tools.provider_daily.assert_not_called()
        self.assertFalse(_check_history(tools, {**row, "revision": 1}))
        for edit in ({"start_date": first + timedelta(days=1)}, {"end_price": Decimal("5")},
                     {"start_hours": 1}, {"end_valid_hours": 24}, {"change_pct": Decimal("40")},
                     {"daily_sha256": "other"}, {"start_request_id": "stale"}, {"start_wire_sha256": "stale"}):
            with self.subTest(edit=edit), self.assertRaises(AssertionError):
                _check_history(tools, {**row, **edit})
        received = lineage["received_at"].isoformat()
        tools.candle_daily.return_value[0]["lineage"] = {
            first.isoformat(): ["earlier", "old-wire", received, "old-digest"],
            last.isoformat(): ["r", "w", received, "d"],
        }
        with self.assertRaises(AssertionError):
            _check_history(tools, row)
        self.assertTrue(_check_history(tools, dict(row, start_request_id="earlier", start_wire_sha256="old-wire")))

    def test_search_terms_bind_as_literal_substrings_across_both_sources(self):
        term = r"AK\%_'; SELECT 1 --"
        for kind in ("spread", "losers"):
            sql, params = self.query(kind, search=term, limit=50)
            self.assertNotIn(term, sql)
            self.assertIn("ILIKE %s ESCAPE '\\'", sql)
            self.assertEqual(params[-3:], (r"%AK\\\%\_'; SELECT 1 --%", Decimal("0"), 50))

    def test_bad_parameters_never_reach_database(self):
        invalid = [
            {"kind": "cheap; DROP TABLE"}, {"kind": []}, {"days": 30}, {"days": True},
            {"days": 7.0}, {"market": "unknown"}, {"kind": "spread", "market": "steam"},
            {"limit": 0}, {"limit": 51}, {"limit": False}, {"limit": 5.0},
            {"search": "x" * 151}, {"search": 1}, {"search": "\x00"},
        ]
        invalid.extend({"min_price": v} for v in (
            True, -1, "NaN", "Infinity", None, "1 OR 1=1", "1e99999999", "1" * 33))
        for params in invalid:
            with self.subTest(params=params), self.assertRaises(ValueError):
                rankings(self.tools, **{"kind": "gainers", **params})
        self.tools._query.assert_not_called()

    def test_role_or_publication_failure_blocks_ranking_query(self):
        conn = MagicMock()
        cursor = conn.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = {"restricted": False}
        with self.assertRaises(PermissionError):
            rankings(ReadOnlyTools(connector=lambda: conn), "cheapest")
        cursor.execute.assert_called_once_with(ROLE_CHECK)


class ComparisonTests(unittest.TestCase):
    now = datetime(2026, 12, 29, 17, tzinfo=timezone.utc)

    def quote(self, code, price, **changes):
        return {
            "market_code": code, "market_hash_name": "A", "batch_id": "b",
            "ask": Decimal(price), "usable_ask": Decimal(price), "currency": "USD",
            "freshness_status": "fresh", "present_in_latest_batch": True,
            "trusted_receipt": True, "ask_state": "positive", "checked_at": self.now,
            "eligible_until": self.now + timedelta(minutes=2), "observed_at": self.now,
            "source_updated_at": self.now, **changes,
        }

    def test_both_extremes_retain_ties_and_ignore_stale_price(self):
        earlier = self.now - timedelta(minutes=10)
        quotes = [
            self.quote("steam", "3"), self.quote("youpin", "2", eligible_until=self.now),
            self.quote("csfloat", "3", source_updated_at=earlier), self.quote("buff", "2"),
            self.quote("skinport", "0.01", freshness_status="stale_source"),
        ]
        result = compare_markets(quotes)
        self.assertEqual(result["market_count"], 4)
        self.assertEqual(result["low_markets"], ["buff", "youpin"])
        self.assertEqual(result["high_markets"], ["csfloat", "steam"])
        self.assertEqual(result["spread_usd"], Decimal("1"))
        self.assertEqual(result["spread_pct"], Decimal("50"))
        self.assertEqual(result["eligible_until"], self.now)
        self.assertEqual(result["oldest_source_at"], earlier)
        self.assertEqual(result["newest_source_at"], self.now)

    def test_all_equal_is_zero_spread(self):
        result = compare_markets([self.quote("steam", "0.01"), self.quote("buff", "0.01")])
        self.assertEqual(result["low_markets"], result["high_markets"])
        self.assertEqual(result["spread_pct"], Decimal("0"))

    def test_no_comparison_for_partial_mixed_or_duplicated_evidence(self):
        first = self.quote("steam", "1")
        self.assertIsNone(compare_markets([]))
        self.assertIsNone(compare_markets([first]))
        for change in ({"batch_id": "other"}, {"market_hash_name": "StatTrak™ A"},
                       {"checked_at": self.now + timedelta(seconds=1)}, {"market_code": "steam"},
                       {"observed_at": None}, {"source_updated_at": None}):
            with self.subTest(change=change):
                self.assertIsNone(compare_markets([first, self.quote("buff", "2", **change)]))

    def test_quote_eligibility_fails_closed(self):
        for change in ({"ask": Decimal(2)}, {"currency": "CNY"}, {"freshness_status": "unknown"},
                       {"present_in_latest_batch": False}, {"trusted_receipt": False},
                       {"ask_state": "zero"}, {"usable_ask": Decimal("NaN")}, {"usable_ask": None},
                       {"eligible_until": self.now - timedelta(microseconds=1)}):
            with self.subTest(change=change):
                self.assertEqual(eligible_quotes([self.quote("steam", "1", **change)]), [])
