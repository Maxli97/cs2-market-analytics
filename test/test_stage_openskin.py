from decimal import Decimal
import gzip
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from src.collect_openskin import collect
from src.stage_openskin import amount, normalize_rows, stage_batch, verify_stage


class StagingTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.input = self.root / "input.body"
        self.input.write_bytes(gzip.compress(b'{"count":1,"updated_at":"2026-11-01T00:00:00.123456789Z",'
            b'"data":{"StatTrak\\u2122 Item":{"steam":{"ask":0.1234567890123456789,"bid":0,"currency":"USD",'
            b'"updated_at":"2026-06-01T00:00:00.123456789Z"},"skinport":null,'
            b'"buff":{"ask":null,"bid":-1,"native_currency":{"ask":1.1234567890123456789,"code":"CNY"}},'
            b'"csfloat":{"ask":5,"highest_bid":4,"bid":99,"patterns":[{"paint_seed":1}]}}}}'))
        self.batch, self.bronze, _ = collect(self.root / "bronze", input_path=self.input)

    def rows(self, path):
        return [json.loads(line) for line in (path / "quotes.jsonl").read_text(encoding="utf-8").splitlines()]

    def test_precision_five_markets_and_source_times(self):
        path, manifest, skipped = stage_batch(self.batch, self.root / "staging")
        self.assertFalse(skipped)
        self.assertEqual(manifest["row_count"], 5)
        rows = {row["market_code"]: row for row in self.rows(path)}
        self.assertEqual(rows["steam"]["ask"], "0.1234567890123456789")
        self.assertEqual(rows["buff"]["native_ask"], "1.1234567890123456789")
        self.assertEqual(rows["steam"]["source_updated_at_raw"], "2026-06-01T00:00:00.123456789Z")
        self.assertEqual(rows["steam"]["market_hash_name"], "StatTrak\u2122 Item")
        self.assertEqual(rows["csfloat"]["bid"], "4")
        self.assertNotIn("patterns", rows["csfloat"])
        self.assertNotIn("paint_seed", rows["csfloat"])
        self.assertIsNone(rows["steam"]["observed_at"])
        self.assertEqual(rows["steam"]["observation_provenance"], "unknown")
        self.assertEqual(verify_stage(path), manifest)

    def test_missing_null_zero_negative_and_no_currency_default(self):
        path, _, _ = stage_batch(self.batch, self.root / "staging")
        rows = {row["market_code"]: row for row in self.rows(path)}
        self.assertEqual(rows["youpin"]["market_state"], "missing")
        self.assertEqual(rows["skinport"]["market_state"], "null")
        self.assertEqual(rows["buff"]["ask_state"], "null")
        self.assertEqual(rows["buff"]["bid_state"], "negative")
        self.assertEqual(rows["steam"]["bid_state"], "zero")
        self.assertEqual(rows["youpin"]["ask_state"], "missing")
        self.assertIsNone(rows["buff"]["currency"])
        self.assertEqual(rows["buff"]["native_currency"], "CNY")

    def test_replay_is_idempotent_and_identity_survives_relocation(self):
        path, manifest, _ = stage_batch(self.batch, self.root / "staging")
        moved = self.root / "moved"
        shutil.copytree(self.batch, moved)
        repeated, repeated_manifest, skipped = stage_batch(moved, self.root / "staging")
        self.assertTrue(skipped)
        self.assertEqual(repeated, path)
        self.assertEqual(repeated_manifest, manifest)

    def test_corrupt_output_is_not_overwritten(self):
        path, _, _ = stage_batch(self.batch, self.root / "staging")
        (path / "quotes.jsonl").write_bytes(b'corrupt\n')
        with self.assertRaises(ValueError):
            stage_batch(self.batch, self.root / "staging")
        self.assertEqual((path / "quotes.jsonl").read_bytes(), b'corrupt\n')

    def test_invalid_native_value_publishes_nothing(self):
        bad = json.loads(gzip.decompress(self.input.read_bytes()))
        bad["data"]["StatTrak\u2122 Item"]["buff"]["native_currency"]["ask"] = True
        self.input.write_text(json.dumps(bad), encoding="utf-8")
        batch, _, _ = collect(self.root / "bad_bronze", input_path=self.input)
        with self.assertRaises(ValueError):
            stage_batch(batch, self.root / "staging")
        self.assertEqual(list((self.root / "staging").rglob("quotes.jsonl")), [])
        self.assertEqual(list((self.root / "staging").rglob(".incomplete-*")), [])

    def test_corrupt_bronze_rejected(self):
        (self.batch / "prices.json.gz").write_bytes(b'corrupt')
        with self.assertRaises(ValueError):
            stage_batch(self.batch, self.root / "staging")
        self.assertFalse((self.root / "staging").exists())

    def test_observation_provenance_retained(self):
        payload = {"updated_at": "2026-11-01T00:00:00Z", "data": {"x": {}}}
        manifest = {**self.bronze, "schema_version": 1, "mode": "live", "observed_at": "2026-11-01T00:05:00Z"}
        row = next(normalize_rows(payload, manifest, "batch"))
        self.assertEqual(row["observation_provenance"], "legacy_request_start")
        self.assertEqual(row["observed_at"], manifest["observed_at"])
        manifest["schema_version"] = 2
        self.assertEqual(next(normalize_rows(payload, manifest, "batch"))["observation_provenance"], "receipt")
        manifest["mode"] = "replay"
        self.assertEqual(next(normalize_rows(payload, manifest, "batch"))["observation_provenance"], "supplied_original")

    def test_invalid_monetary_types(self):
        for value in (True, "1", Decimal("Infinity")):
            with self.assertRaises(ValueError):
                amount({"ask": value}, "ask")
