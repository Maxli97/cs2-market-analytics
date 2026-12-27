import copy
import unittest

from src.openskin_bulk import utc_timestamp, validate_bulk


def bulk():
    return {"count": 1, "updated_at": "2026-11-01T00:00:00.123456789Z", "data": {
        "StatTrak™ Example": {"steam": {"ask": 0, "bid": None, "updated_at": "2026-10-31T00:00:00Z"},
                              "skinport": None, "unknown_source_field": [1, 2]}}}


class BulkTests(unittest.TestCase):
    def test_preserves_zero_missing_unknown_and_source_timestamp(self):
        payload = bulk()
        original = copy.deepcopy(payload)
        result = validate_bulk(payload)
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["source_updated_at"], payload["updated_at"])
        self.assertEqual(payload, original)

    def test_count_mismatch_boolean_and_empty_rejected(self):
        for count in (True, 0, 2, "1"):
            with self.subTest(count=count), self.assertRaises(ValueError):
                validate_bulk({**bulk(), "count": count})

    def test_bad_quote_types_and_nonfinite_prices_rejected(self):
        for value in (True, "1", float("nan"), float("inf")):
            payload = bulk()
            payload["data"]["StatTrak™ Example"]["steam"]["ask"] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_bulk(payload)
        payload = bulk()
        payload["data"]["StatTrak™ Example"]["steam"] = []
        with self.assertRaises(ValueError):
            validate_bulk(payload)

    def test_timezone_is_required(self):
        for value in (None, "yesterday", "2026-01-01T00:00:00"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                utc_timestamp(value)
        self.assertEqual(utc_timestamp("2026-01-01T01:00:00+01:00").hour, 0)

    def test_empty_names_and_nonobject_items_rejected(self):
        for data in ({"": {}}, {"item": []}):
            with self.subTest(data=data), self.assertRaises(ValueError):
                validate_bulk({**bulk(), "data": data})
