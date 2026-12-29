import json
import unittest
from unittest.mock import Mock

from src.openskin_history import plan_history
from src.openskin_raw import HTTPError
from src.provider import download, series, URL


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.plan = plan_history(["B", "A"], "steam", "daily", "2026-11-29", "2026-12-28")[0]

    def sample(self, time):
        scope = {k: v for k, v in self.plan.items() if k != "items"}
        return json.dumps(dict(scope, count=2, data={"A": [
            {"timestamp": time, "price": 0, "volume": 0}], "B": []})).encode()

    def test_empty_zero_and_unknown_remain_distinct(self):
        result, grouped = series(self.plan, self.sample("2026-12-01T00:00:00Z"))
        self.assertEqual(result["empty_items"], ["B"])
        self.assertEqual(grouped, {"A": {"2026-12-01": ["0", 0, None]}, "B": {}})

    def test_reject_wrong_grain(self):
        with self.assertRaises(ValueError):
            series(self.plan, self.sample("2026-12-01T01:00:00Z"))

    def test_transient_retry_bounded(self):
        wait = Mock()
        fetch = Mock(side_effect=[TimeoutError(), HTTPError(503, URL), b"ok"])
        self.assertEqual(download(self.plan, fetch, wait), b"ok")
        self.assertEqual([c.args[0] for c in wait.call_args_list], [5, 10])
        fetch = Mock(side_effect=TimeoutError())
        with self.assertRaises(TimeoutError):
            download(self.plan, fetch, wait)
        self.assertEqual(fetch.call_count, 3)

    def test_no_rate_limit_retry(self):
        for code in (400, 403, 429):
            fetch = Mock(side_effect=HTTPError(code, URL))
            with self.assertRaises(HTTPError):
                download(self.plan, fetch, Mock())
            fetch.assert_called_once()
