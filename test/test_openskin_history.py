import gzip
import json
import unittest

from src.openskin_history import plan_history, validate_history


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.args = ("steam", "hourly", "2026-01-01", "2026-01-02")
        self.request = plan_history(["B", "A"], *self.args)[0]
        self.scope = {k: v for k, v in self.request.items() if k != "items"}
        self.point = {"timestamp": "2026-01-02T23:00:00Z", "price": 1, "volume": None, "volume_24h": 17}
        self.body = {**self.scope, "count": 2, "data": {"A": [self.point], "B": []}}

    def test_stable_pages_preserve_item_names(self):
        names = ["item " + str(i) for i in range(47004)]
        plans = plan_history(reversed(names), *self.args)
        self.assertEqual(len(plans), 95)
        self.assertEqual(len(plans[-1]["items"]), 4)
        self.assertEqual(plans, plan_history(names, *self.args))
        self.assertEqual(sum(len(b["items"]) for b in plans), len(names))

    def test_invalid_requests(self):
        for names, size in ((["X", "X"], 1), ([""], 1), ([], 3), (["Y"], True), (["Z"], 501)):
            with self.assertRaises(ValueError):
                plan_history(names, *self.args, batch_size=size)
        with self.assertRaises(ValueError):
            plan_history(["A"], "steam", "daily", "2026-01-04", "2026-01-03")

    def test_exact_history_never_becomes_an_ask(self):
        wire = json.dumps(self.body).replace('"price": 1', '"price": 1.000000000000000004').encode()
        result = validate_history(self.request, gzip.compress(wire))
        self.assertEqual(result["empty_items"], ["B"])
        row, = result["rows"]
        self.assertEqual(row["history_price_usd"], "1.000000000000000004")
        self.assertNotIn("ask", row)
        self.assertIsNone(row["volume"])
        self.assertEqual(row["volume_24h"], 17)
        revised = validate_history(self.request, json.dumps(self.body).encode())
        self.assertEqual(result["request_id"], revised["request_id"])
        self.assertNotEqual(result["wire_sha256"], revised["wire_sha256"])

    def test_rejects_missing_series_wrong_scope_and_bad_counts(self):
        for change in ({"data": {"A": [self.point]}}, {"count": True}, {"marketplace": "buff"},
                       {"data": {"B": [], "C": []}}, {"interval": "daily"}, {"to": None}):
            with self.assertRaises(ValueError):
                validate_history(self.request, json.dumps({**self.body, **change}).encode())

    def test_utc_duplicate_price_and_volume_validation(self):
        for points in ([self.point, dict(self.point, timestamp="2026-01-03T00:00:00+01:00")],
                       [dict(self.point, timestamp="2026-01-03T00:00:00Z")], [dict(self.point, price=True)],
                       [dict(self.point, volume=-1)], [dict(self.point, volume_24h=1.5)]):
            self.body["data"]["A"] = points
            with self.assertRaises(ValueError):
                validate_history(self.request, json.dumps(self.body).encode())
        with self.assertRaisesRegex(ValueError, "Duplicate JSON key"):
            validate_history(self.request, b'{"data":{},"data":{}}')
