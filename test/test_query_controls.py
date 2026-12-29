"""Offline checks of public dashboard backpressure and snapshot-aware caching."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import sys
from threading import BoundedSemaphore, Event
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

from dashboard import sql_tools as sql


class QueryControlsTests(unittest.TestCase):
    def setUp(self):
        self.conn = MagicMock()
        self.conn.info = SimpleNamespace(host="localhost", port=5432, dbname="cs2", user="reader")
        self.cur = self.conn.cursor.return_value.__enter__.return_value
        self.cur.fetchone.return_value = {"restricted": True, "publication": "snapshot-1"}
        self.cur.fetchall.return_value = [{"market_hash_name": "item"}]
        self.connect = Mock(return_value=self.conn)
        driver = SimpleNamespace(connect=self.connect, IsolationLevel=SimpleNamespace(REPEATABLE_READ="rr"))
        self.enterContext(patch.dict(sys.modules, {"psycopg": driver,
                                                   "psycopg.rows": SimpleNamespace(dict_row=object())}))
        self.enterContext(patch.object(sql, "_CACHE", sql.OrderedDict()))
        self.reader = sql.ReadOnlyTools()

    def test_hot_search_still_checks_publication_and_does_not_share_mutable_rows(self):
        rows = self.reader.search_items("item")
        rows[0]["market_hash_name"] = "modified"
        self.assertEqual(sql.ReadOnlyTools().search_items("item"), [{"market_hash_name": "item"}])
        self.assertEqual(self.conn.isolation_level, "rr")
        self.assertEqual(self.cur.fetchall.call_count, 1)
        self.assertEqual(self.cur.fetchone.call_count, 2)
        self.cur.fetchone.return_value = {"restricted": False, "publication": "snapshot-1"}
        with self.assertRaises(PermissionError):
            self.reader.search_items("item")
        self.cur.execute.assert_called_with(sql.ROLE_CHECK)
        self.assertEqual(self.cur.fetchall.call_count, 1)

    def test_new_batch_database_role_and_limit_cannot_reuse_results(self):
        self.reader.search_items("item")
        self.cur.fetchone.return_value["publication"] = "snapshot-2"
        self.reader.search_items("item")
        self.conn.info.user = "other"
        self.reader.search_items("item")
        self.conn.info.dbname = "other"
        self.reader.search_items("item")
        self.reader.search_items("item", limit=5)
        self.assertEqual(self.cur.fetchall.call_count, 5)

    def test_empty_result_cached_but_latest_health_and_provider_always_requeried(self):
        self.cur.fetchall.return_value = []
        for _ in range(2):
            self.reader.search_items("unknown")
            self.reader.latest_prices("item")
            self.reader.health()
            self.reader.provider_daily("item")
        self.assertEqual(self.cur.fetchall.call_count, 7)
        self.assertEqual(self.cur.fetchone.call_count, 8)

    def test_typed_history_preserves_moving_boundary_and_clock_reversal(self):
        now = datetime(2026, 1, 5, 0, 0, 5, tzinfo=timezone.utc)
        self.cur.fetchall.return_value = [
            {"observed_at": now + timedelta(seconds=1), "ask": Decimal("0.00000000000001")},
            {"observed_at": now, "ask": None},
        ]
        for offset, count in ((0, 2), (1, 1), (2, 0), (-1, 2)):
            rows = self.reader._query(sql.HISTORY, ("item", now + timedelta(seconds=offset), 2))
            self.assertEqual(len(rows), count)
            if rows:
                self.assertEqual(rows[0]["ask"], Decimal("0.00000000000001"))
        self.assertEqual(self.cur.fetchall.call_count, 2)

    @patch("dashboard.sql_tools.monotonic")
    def test_ttl_and_lru_size_limits(self, clock):
        clock.return_value = 100
        self.reader.daily_prices("item")
        self.reader.daily_prices("item")
        self.assertEqual(self.cur.fetchall.call_count, 1)
        clock.return_value += sql._CACHE_SECONDS
        self.reader.daily_prices("item")
        self.assertEqual(self.cur.fetchall.call_count, 2)
        with patch.object(sql, "_MAX_KEYS", 2):
            for name in ("aa", "bb", "aa", "cc", "aa"):
                self.reader.search_items(name)
            self.assertEqual(len(sql._CACHE), 2)
            self.assertEqual(self.cur.fetchall.call_count, 5)
        with patch.object(sql, "_MAX_ROWS", 2):
            self.cur.fetchall.return_value = [{"a": 1}, {"a": 2}]
            self.reader.search_items("dd")
            self.assertEqual(len(sql._CACHE), 1)

    def test_custom_connections_and_no_publication_are_not_cached(self):
        for _ in range(2):
            sql.ReadOnlyTools(connector=self.connect).search_items("item")
        self.cur.fetchone.return_value = {"restricted": True, "publication": None}
        for _ in range(2):
            self.reader.search_items("item")
        self.assertEqual(self.cur.fetchall.call_count, 4)
        self.assertFalse(sql._CACHE)

    @patch.object(sql, "_WAIT_SECONDS", 0)
    def test_process_limit_applies_before_connect_and_releases_on_failure(self):
        entered, finish = Event(), Event()

        def blocked_connect():
            entered.set()
            finish.wait(timeout=3)
            raise OSError("unavailable")

        with patch.object(sql, "_SLOTS", BoundedSemaphore(1)), ThreadPoolExecutor(max_workers=1) as pool:
            active = pool.submit(sql.ReadOnlyTools(connector=blocked_connect).health)
            try:
                self.assertTrue(entered.wait(timeout=2))
                with self.assertRaises(TimeoutError):
                    self.reader.search_items("item")
                self.connect.assert_not_called()
            finally:
                finish.set()
            with self.assertRaises(OSError):
                active.result(timeout=2)
            self.reader.search_items("item")
            self.connect.assert_called_once()


if __name__ == "__main__":
    unittest.main()
