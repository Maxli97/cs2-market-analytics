"""Offline V4 screen boundaries, receipt lineage and safe degraded results."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
import json
from unittest import TestCase
from unittest.mock import Mock

from dashboard import risk_prices as prices
from dashboard.sql_tools import ReadOnlyTools
from src.openskin_bulk import MARKETS
from test.test_candles import DAY, TODAY, bar, series


NOW = datetime.combine(TODAY, datetime.min.time(), timezone.utc) + timedelta(hours=20)
HOUR = timedelta(hours=1)
ITEM = "StatTrak™ AK-47 | Redline (Field-Tested)"


def ask(**fields):
    end = NOW - HOUR / 2
    previous = end - HOUR * 6
    return {**dict(as_of=end, prior_at=previous, prior_batch="before", batch_id="after",
                   market_hash_name=ITEM, market_code="steam", observed_at=end,
                   source_updated_at=end, prior_source=previous, eligible_until=end + HOUR,
                   checked=1209, new_price=D("90.000"), old_price=D("100.00")), **fields}


def candles(last="105", days=30):
    def two_hours(value):
        return dict(bar(value), hours=2, valid=2, sum=str(2 * D(value)))

    row = series([None] * (30 - days) + [two_hours("100")] * (days - 1) + [two_hours(last)])
    row["market_hash_name"] = ITEM
    row["lineage"] = {
        row["first_day"].isoformat(): ["original", "wire-A", (NOW - DAY).isoformat(), "day-A"],
        row["last_day"].isoformat(): ["newest", "wire-B", NOW.isoformat(), "day-B"],
    }
    return row


def run(asks=(), daily=(), now=NOW):
    def read(sql, params):
        if params[0] != "steam":
            return []
        result = asks if sql == prices._ASKS else daily
        if isinstance(result, Exception):
            raise result
        return result

    tools = ReadOnlyTools()
    tools._query = Mock(side_effect=read)
    return prices.scan(tools, now)


def coverage(data, window):
    return next(row for row in data["coverage"] if row["market"] == "steam" and row["window"] == window)


class PriceRiskTests(TestCase):
    def test_reader_scope_and_query_limits(self):
        tools = Mock()
        tools._query.return_value = []
        result = prices.scan(tools, NOW)
        self.assertEqual(10, len(result["coverage"]))
        self.assertEqual(10, tools._query.call_count)
        self.assertFalse(result["alerts"])
        for call in tools._query.call_args_list:
            sql, params = call.args
            self.assertIn(params[0], MARKETS)
            self.assertEqual(sql.count("%s"), len(params))
            self.assertTrue(sql.endswith("LIMIT 50"))
            if sql == prices._ASKS:
                for gate in ("marts.market_prices", "q.freshness_status='fresh'",
                             "h.observation_provenance='receipt'", "h.currency='USD'",
                             "q.source_freshness_seconds", "q.source_updated_at>h.source_updated_at",
                             "q.checked_at<=q.eligible_until", "JOIN latest n USING(source_url)",
                             "b.collection_hour=", "b.source_mode='live'", "b.bronze_schema_version=2"):
                    self.assertIn(gate, sql)
            else:
                self.assertEqual(sql, prices._CLOSES)
                self.assertEqual(TODAY - DAY, params[-1])
                self.assertGreater(sql.index("c.last_day=%s"), sql.index("FROM candidates c"))
                self.assertIn("marts.candle_daily", sql)
                self.assertIn("last_day=(statement_timestamp() AT TIME ZONE 'UTC')::date-1", sql)

    def test_aware_clock_only(self):
        with self.assertRaises(ValueError):
            run(now=NOW.replace(tzinfo=None))
        offset = timezone(timedelta(hours=9))
        self.assertEqual(run([ask()], [candles()]), run([ask()], [candles()], NOW.astimezone(offset)))

    def test_signed_thresholds_and_exact_daily_receipts(self):
        data = run([ask()], [candles()])
        intraday, daily = data["alerts"]
        self.assertEqual(data, json.loads(json.dumps(data, allow_nan=False)))
        self.assertEqual((-10.0, ITEM, "100.00", "90.000", "before", "after"),
                         tuple(intraday[k] for k in ("change_pct", "item", "previous", "current",
                                                     "previous_batch_id", "batch_id")))
        self.assertEqual(1209, coverage(data, "6h")["checked"])
        self.assertEqual((5.0, 14, 5.0, 2, 2, "1d"),
                         tuple(daily[k] for k in ("change_pct", "reference_count", "threshold_pp",
                                                  "valid", "previous_valid", "window")))
        self.assertEqual("newest", daily["receipt"]["request_id"])
        self.assertEqual("original", daily["previous_receipt"]["request_id"])
        self.assertEqual((TODAY - DAY).isoformat(), daily["at"])
        self.assertEqual((TODAY - DAY * 2).isoformat(), daily["previous_at"])
        self.assertEqual(1, coverage(data, "1d")["checked"])

    def test_insufficient_history_and_low_coverage_do_not_count_as_tested(self):
        thin = candles()
        thin["samples"][thin["last_day"].isoformat()] = bar("105")
        for row in (thin, candles(days=11)):
            result = run(daily=[row])
            self.assertEqual("unavailable", coverage(result, "1d")["status"])
            self.assertFalse(result["alerts"])
        self.assertEqual(10, run(daily=[candles(days=12)])["alerts"][0]["reference_count"])

    def test_healthy_no_anomalies_distinguishable_from_missing_evidence(self):
        counts = ask(market_hash_name=None)
        data = run([counts], [candles("104.99")])
        self.assertFalse(data["alerts"])
        self.assertEqual("ok", coverage(data, "6h")["status"])
        self.assertEqual("ok", coverage(data, "1d")["status"])
        self.assertEqual("unavailable", coverage(run([dict(counts, checked=0)]), "6h")["status"])

    def test_reject_tiny_moves_under_threshold_and_repeated_source(self):
        for bad in (ask(old_price=D("0.01"), new_price=D("1")),
                    ask(old_price=D("0.2"), new_price=D("0.28")),
                    ask(new_price=D("90.001")), ask(new_price=D("NaN")),
                    ask(market_code="buff"), ask(source_updated_at=ask()["prior_source"]),
                    ask(eligible_until=NOW - HOUR)):
            self.assertFalse(run([bad])["alerts"])
        self.assertEqual(10, run([ask(old_price=D("1.00"), new_price=D("1.10"))])["alerts"][0]["change_pct"])

    def test_no_substitute_for_missing_or_stale_slots_and_dates(self):
        for bad in (ask(prior_at=NOW - HOUR * 7), ask(as_of=NOW - HOUR * 3, prior_at=NOW - HOUR * 9)):
            data = run([bad])
            self.assertFalse(data["alerts"])
            self.assertEqual("unavailable", coverage(data, "6h")["status"])
        stale = dict(candles(), last_day=TODAY - 2 * DAY)
        self.assertFalse(run(daily=[stale])["alerts"])

    def test_failure_isolation_and_no_error_text_in_snapshot(self):
        data = run(TimeoutError("private database connection detail"), [candles()])
        self.assertNotIn("private", json.dumps(data))
        self.assertEqual("error", coverage(data, "6h")["status"])
        self.assertEqual("ok", coverage(data, "1d")["status"])
        self.assertEqual(["1d"], [row["window"] for row in data["alerts"]])
