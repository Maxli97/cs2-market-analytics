"""Offline tests for tab-local, opt-in USD ask alerts."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import sys
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch

from dashboard.sql_tools import ReadOnlyTools, ROLE_CHECK
from dashboard.watch import MAX_EVENTS, POLL_SECONDS, Watch, WATCH_QUOTES, render_watch


NOW = datetime(2026, 12, 29, 18, tzinfo=timezone.utc)
ITEM = "StatTrak™ AK-47 | Redline (Field-Tested)"


def quote(price="10.50", **changes):
    row = dict(market_hash_name=ITEM, market_code="steam", currency="USD",
               ask_state="positive", ask=Decimal(price), usable_ask=Decimal(price),
               freshness_status="fresh", present_in_latest_batch=True, trusted_receipt=True,
               checked_at=NOW, eligible_until=NOW, observed_at=NOW - timedelta(hours=2),
               source_updated_at=NOW - timedelta(hours=7), batch_id="batch-1")
    return {**row, **changes}


class WatchTests(TestCase):
    def setUp(self):
        self.tools = Mock()
        self.watch = Watch()
        self.watch.add(ITEM, "steam", "<=", "10.50")

    def check(self, *rows):
        self.tools._query.return_value = list(rows)
        return self.watch.check(self.tools)

    def test_unsupported_inputs_are_rejected(self):
        for amount in (None, True, 0.1, "", "0", "0.0", "-1", "NaN", "Infinity",
                       "2e-1", "1,00", "0.1.3", "1" * 33):
            with self.subTest(amount=amount), self.assertRaises(ValueError):
                self.watch.add(ITEM, "steam", "<=", amount)
        for name, market, operator in (("", "steam", ">="), (ITEM, "all", ">="),
                                       (ITEM, "steam", ">"), ("x" * 301, "steam", "<=")):
            with self.assertRaises(ValueError):
                self.watch.add(name, market, operator, "3.99")
        self.assertEqual(len(self.watch.rules), 1)

    def test_one_bound_query_for_five_rules_on_distinct_items(self):
        names = [ITEM, "x'; --", "★ Exact", "A", "B"]
        for name in names[1:]:
            self.watch.add(name, "steam", ">=", "0.01")
        with self.assertRaises(ValueError):
            self.watch.add("C", "steam", "<=", "0.01")
        self.check(*(quote(market_hash_name=name) for name in names))
        self.tools._query.assert_called_once_with(WATCH_QUOTES, (names, ["steam"] * 5))
        self.assertNotIn(names[1], WATCH_QUOTES)
        self.assertIn("LIMIT 5", WATCH_QUOTES)
        self.assertEqual(len(self.watch.events), 5)

    def test_role_gate_and_empty_rules(self):
        conn = MagicMock()
        cursor = conn.cursor.return_value.__enter__.return_value
        reader = ReadOnlyTools(connector=lambda: conn)
        Watch().check(reader)
        cursor.execute.assert_not_called()
        cursor.fetchone.return_value = {"restricted": False}
        with self.assertRaises(PermissionError):
            self.watch.check(reader)
        cursor.execute.assert_called_once_with(ROLE_CHECK)
        self.assertFalse(self.watch.events)

    def test_inclusive_exact_thresholds_share_quote_and_keep_lineage(self):
        self.assertFalse(self.watch.add(ITEM, "steam", "<=", "10.500"))
        self.watch.add(ITEM, "steam", ">=", "10.50000000000000001")
        self.check(quote())
        self.tools._query.assert_called_once_with(WATCH_QUOTES, ([ITEM], ["steam"]))
        self.assertEqual(len(self.watch.events), 1)
        event = self.watch.events[0]
        self.assertEqual(event["rule"].condition(), "≤ 10.50 USD")
        self.assertEqual(event["rule"].item, ITEM)
        self.assertEqual(event["amount"], Decimal("10.50"))
        for key in ("batch_id", "checked_at", "observed_at", "source_updated_at"):
            self.assertEqual(event[key], quote()[key])
        self.check(quote("10.50000000000000001", batch_id="batch-2"))
        self.assertEqual(len(self.watch.events), 2)
        self.assertEqual(self.watch.events[0]["rule"].condition(), "≥ 10.50000000000000001 USD")
        self.assertEqual(self.watch.events[0]["batch_id"], "batch-2")

    def test_only_verified_eligible_ask_can_trigger(self):
        for change in ({"ask": Decimal(5)}, {"ask_state": "missing"}, {"currency": "CNY"},
                       {"freshness_status": "stale_source"}, {"usable_ask": None},
                       {"eligible_until": NOW - timedelta(microseconds=1)},
                       {"present_in_latest_batch": False}, {"trusted_receipt": False},
                       {"usable_ask": 0.5}, {"usable_ask": Decimal("NaN")}):
            with self.subTest(change=change):
                self.assertFalse(self.check(quote(**change)))
                self.assertFalse(self.watch.events)

    def test_missing_quotes_failures_and_repeated_hits_do_not_rearm(self):
        self.check(quote())
        self.check()
        self.check(quote("15", freshness_status="stale_observation"))
        self.tools._query.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            self.watch.check(self.tools)
        self.tools._query.side_effect = None
        self.check(quote("9", batch_id="batch-2"))
        self.assertEqual(len(self.watch.events), 1)
        self.check(quote("11"))
        self.check(quote("9"))
        self.assertEqual(len(self.watch.events), 2)

    def test_inconsistent_results_do_not_partially_trigger(self):
        self.watch.add(ITEM, "buff", "<=", "15")
        for extra in (quote(), quote(market_hash_name="Other"), quote(market_code="csfloat"),
                      quote(market_code="buff", batch_id="batch-2"),
                      quote(market_code="buff", checked_at=NOW - timedelta(seconds=1)),
                      quote(market_code="buff", source_updated_at=None)):
            with self.assertRaises(ValueError):
                self.check(quote(), extra)
            self.assertFalse(self.watch.events)

    def test_separate_tabs_removal_and_bounded_event_log(self):
        other = Watch()
        for index in range(MAX_EVENTS + 1):
            self.check(quote("2", batch_id=str(index)))
            self.check(quote("12"))
        self.watch.remove(next(iter(self.watch.rules)))
        self.tools.reset_mock()
        self.watch.check(self.tools)
        self.tools._query.assert_not_called()
        self.assertFalse(other.events or other.rules)
        self.assertEqual(len(self.watch.events), MAX_EVENTS)
        self.assertEqual(self.watch.events[0]["batch_id"], str(MAX_EVENTS))
        self.assertEqual(self.watch.events[-1]["batch_id"], "1")

    def test_fragment_timer_only_while_opted_in_and_manual_check_is_rate_limited(self):
        st = MagicMock()
        st.session_state = {}
        st.fragment.side_effect = lambda *, run_every: lambda fn: fn
        st.columns.side_effect = lambda sizes: [MagicMock() for _ in sizes]
        self.tools._query.return_value = [quote()]
        with patch.dict(sys.modules, {"streamlit": st}):
            render_watch(None, "zh", self.tools)
            st.fragment.assert_called_with(run_every=None)
            self.tools._query.assert_not_called()
            watch = st.session_state["_price_watch"]
            watch.add(ITEM, "steam", "<=", "10.50")
            render_watch(None, "en", self.tools)
            st.fragment.assert_called_with(run_every=POLL_SECONDS)
            st.button.assert_called_with("Check now", key="watch_check")
            self.tools._query.assert_called_once()
            self.assertEqual(len(watch.events), 1)
            with patch("dashboard.watch.allow_rerun", return_value=False):
                render_watch(None, "zh", self.tools)
            self.tools._query.assert_called_once()
            watch.remove(next(iter(watch.rules)))
            render_watch(None, "zh", self.tools)
            st.fragment.assert_called_with(run_every=None)
            self.tools._query.assert_called_once()
            self.assertEqual(st.dataframe.call_args.args[0][0]["触发卖价（USD）"], "10.50")
