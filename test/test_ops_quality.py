"""Offline, deterministic quality checks. No production connection or credentials."""
from datetime import datetime, timedelta, timezone
import json
from unittest import TestCase
from unittest.mock import MagicMock, Mock

from dashboard import ops_quality as quality
from src.openskin_bulk import MARKETS


NOW = datetime(2027, 1, 1, 23, 15, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)


def slot(key):
    receipt = datetime.strptime(key, "%Y%m%dT%H0000Z").replace(tzinfo=timezone.utc) + timedelta(minutes=42)
    return dict(slot=key, receipt=receipt, tested_at=receipt+timedelta(minutes=24),
                batches=1, passed=1, size=500, variants=100)


def prices(code):
    return dict(market_code=code, total=100, eligible=70, stale_source=15, stale_receipt=0,
                unavailable=15, future=0, receipt=NOW-HOUR, source=NOW-HOUR, measured=NOW,
                policy=4200, variants=100)


def daily(code, kind, lag=1):
    last = NOW.date() - DAY * lag
    return dict(kind=kind, market_code=code, first_day=last-29*DAY, last_day=last, revision=54,
                covered=85, total=100, variants=100)


def records(sql, params):
    if sql == quality._HOURLY:
        return [slot(k) for k in params[0]]
    if sql == quality._QUOTES:
        return [prices(k) for k in MARKETS]
    if sql == quality._DAILY:
        return [daily(k, kind) for kind in ("native", "candle") for k in MARKETS]
    raise AssertionError("Unexpected statement")


def reader(effect=records):
    tools = Mock()
    tools._query.side_effect = effect
    return tools


class QualityTests(TestCase):
    def test_static_queries_have_explicit_result_bounds_and_skip_lineage(self):
        db = reader()
        doc = quality.collect(db, NOW)
        self.assertEqual(doc["status"], "ok")
        self.assertEqual(len(doc["daily"]["rows"]), 10)
        self.assertEqual(doc["daily"]["revision"], 54)
        self.assertEqual(doc["hourly"]["tested"], 24)
        self.assertEqual(doc["quotes"]["eligible"], 350)
        self.assertEqual(doc["quotes"]["total"], 500)
        self.assertEqual(db._query.call_count, 3)
        for call, limit in zip(db._query.call_args_list, (24, 6, 11)):
            sql, args = call.args
            self.assertTrue(sql.endswith(f"LIMIT {limit}"))
            self.assertEqual(sql.count("%s"), len(args))
            self.assertNotIn("lineage", sql)
            self.assertNotIn("fact_price_history", sql)
        self.assertEqual(json.loads(json.dumps(doc)), doc)

    def test_utc_hour_deadline_and_year_boundary(self):
        local = datetime(2026, 12, 31, 17, 14, 59, tzinfo=timezone(timedelta(hours=-7)))
        for timestamp, newest in ((local, "20261231T220000Z"), (local+timedelta(seconds=1), "20261231T230000Z")):
            doc = quality.collect(reader(), timestamp)
            self.assertEqual(doc["hourly"]["rows"][0]["slot"], newest)
            self.assertEqual(doc["hourly"]["tested"], 24)
        with self.assertRaises(ValueError):
            quality.collect(reader(), NOW.replace(tzinfo=None))

    def test_absent_duplicate_untested_mismatched_and_wrong_receipt(self):
        def damaged(sql, args):
            rows = records(sql, args)
            if sql == quality._HOURLY:
                rows[0].update(batches=0, receipt=None, tested_at=None, size=None)
                rows[1].update(batches=2)
                rows[2].update(tested_at=None)
                rows[3].update(size=495)
                rows[4].update(receipt=NOW)
            return rows
        h = quality.collect(reader(damaged), NOW)["hourly"]
        self.assertEqual((h["missing"], h["duplicates"], h["tested"]), (1, 1, 19))
        self.assertEqual([r["status"] for r in h["rows"][:5]], ["missing", "duplicate", "untested", "size", "receipt"])
        self.assertEqual(h["status"], "warning")

    def test_source_staleness_and_collector_lag_are_separate(self):
        def delayed(sql, args):
            rows = records(sql, args)
            if sql == quality._QUOTES:
                rows[0].update(eligible=0, stale_receipt=70, receipt=NOW-3*HOUR)
                rows[1].update(eligible=68, future=1)
            return rows

        q = quality.collect(reader(delayed), NOW)["quotes"]
        self.assertEqual(q["status"], "warning")
        self.assertEqual(q["rows"][0]["stale_source"], 15)
        self.assertEqual(q["rows"][0]["stale_receipt"], 70)
        self.assertEqual(q["rows"][1]["other"], 1)

    def test_pending_daily_run_deadline_and_mixed_revision(self):
        def lagged(sql, args):
            if sql == quality._DAILY:
                return [daily(k, kind, 2) for k in MARKETS for kind in ("native", "candle")]
            return records(sql, args)
        deadline = NOW.replace(hour=18)
        for at, status in ((deadline-timedelta(seconds=1), "pending"), (deadline, "warning")):
            doc = quality.collect(reader(lagged), at)
            self.assertEqual(doc["status"], status)
            self.assertEqual(doc["daily"]["last_day"], "2026-12-30")
            self.assertEqual(doc["daily"]["target"], "2026-12-31")
        series = records(quality._DAILY, ())
        series[0]["revision"] = 53
        doc = quality.collect(reader(lambda sql, args: series if sql == quality._DAILY else records(sql,args)), NOW)
        self.assertEqual(doc["daily"]["status"], "warning")
        self.assertIsNone(doc["daily"]["revision"])
        self.assertIsNone(doc["daily"]["last_day"])

    def test_absent_market_and_empty_daily_endpoint_cannot_be_green(self):
        def partial(sql, args):
            rows = records(sql, args)
            if sql == quality._QUOTES:
                rows.pop()
            if sql == quality._DAILY:
                rows[1]["covered"] = 0
            return rows
        doc = quality.collect(reader(partial), NOW)
        self.assertEqual(doc["daily"]["status"], "warning")
        self.assertEqual(doc["quotes"]["status"], "warning")
        self.assertEqual(doc["hourly"]["status"], "ok")

    def test_failure_isolation_and_localized_rendering_without_leaking_error_text(self):
        for error, reason in [(PermissionError(), "gate"), (TimeoutError(), "timeout"),
                              (ValueError(), "invalid"), (RuntimeError(), "query")]:
            def gated(sql, args):
                if sql == quality._QUOTES:
                    raise type(error)("private details")
                return records(sql, args)
            doc = quality.collect(reader(gated), NOW)
            self.assertEqual(doc["status"], "error")
            self.assertEqual(doc["quotes"]["reason"], reason)
            self.assertEqual(doc["daily"]["status"], "ok")
            self.assertNotIn("private details", json.dumps(doc))
            for lang in ("zh", "en"):
                st = MagicMock()
                st.columns.return_value = [Mock(), Mock(), Mock()]
                quality.render(st, doc, lang, lambda zh, en: zh if lang == "zh" else en)
                self.assertEqual(st.dataframe.call_count, 2)
                st.warning.assert_called_once()
                self.assertNotIn("private details", str(st.mock_calls))

    def test_tables_in_both_languages(self):
        doc = quality.collect(reader(), NOW)
        for lang, header in (("zh", "来源过期"), ("en", "Stale source")):
            st = MagicMock()
            st.columns.return_value = [Mock(), Mock(), Mock()]
            quality.render(st, doc, lang, lambda zh, en: zh if lang == "zh" else en)
            tables = [c.args[0] for c in st.dataframe.call_args_list]
            self.assertEqual(list(map(len, tables)), [24, 5, 10])
            self.assertIn(header, tables[1][0])
