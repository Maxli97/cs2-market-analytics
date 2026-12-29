import gzip
import json
import unittest

from src.audit_provider import reconcile_batch
from src.openskin_history import plan_history, validate_history


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.request = plan_history(["A", "B"], "buff", "daily", "2026-11-29", "2026-12-28")[0]
        payload = dict(self.request)
        payload.pop("items")
        payload.update(count=2, data={"A": [
            dict(timestamp="2026-12-01T00:00:00Z", price=0, volume=0)], "B": []})
        self.wire = gzip.compress(json.dumps(payload).encode())
        evidence = validate_history(self.request, self.wire)
        self.metadata = (evidence["request_id"], evidence["wire_sha256"], 1, 1)
        self.stored = {"A": {"2026-12-01": ["0", 0, None]}, "B": {}}

    def check_batch(self):
        return reconcile_batch(self.request, self.wire, self.metadata, self.stored)

    def test_sparse_zero_and_empty(self):
        self.assertEqual(self.check_batch(), ({"2026-12-01": 1}, 1))

    def test_bad_hash_or_count(self):
        original = self.metadata
        for pos in range(4):
            self.metadata = original[:pos] + (None,) + original[pos+1:]
            with self.assertRaises(ValueError):
                self.check_batch()

    def test_missing_series(self):
        del self.stored["B"]
        with self.assertRaises(ValueError):
            self.check_batch()

    def test_added_point(self):
        self.stored["B"]["2026-12-10"] = ["2", None, None]
        with self.assertRaises(ValueError):
            self.check_batch()

    def test_changed_point_or_volume(self):
        for values in (["0", None, None], ["0", 0, 1], ["1", 0, None]):
            self.stored["A"]["2026-12-01"] = values
            with self.assertRaises(ValueError):
                self.check_batch()
