import gzip
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.collect_openskin import collect, verify_batch


def response(count=1):
    return {"count": count, "updated_at": "2026-11-01T00:00:00Z", "data": {"item": {"steam": {"ask": 1}}}}


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name) / "bronze"
        self.payload = response()
        self.wire = gzip.compress(json.dumps(self.payload).encode(), mtime=0)
        self.input = Path(self.folder.name) / "input.body"
        self.input.write_bytes(self.wire)

    def test_live_gzip_preserved_and_repeat_skips_network(self):
        with patch("src.collect_openskin.fetch_json", return_value=(self.payload, {"status": 200}, self.wire)) as fetch:
            path, manifest, skipped = collect(self.root)
            self.assertFalse(skipped)
            self.assertEqual((path / "prices.json.gz").read_bytes(), self.wire)
            self.assertEqual(verify_batch(path), manifest)
            self.assertTrue(collect(self.root)[2])
            self.assertEqual(fetch.call_count, 1)

    def test_replay_without_known_observation_does_not_invent_one(self):
        path, manifest, skipped = collect(self.root, input_path=self.input)
        self.assertIsNone(manifest["observed_at"])
        self.assertEqual(path.parent.name, "replay")
        self.assertTrue(collect(self.root, input_path=self.input)[2])

    def test_replay_normalizes_hour_to_utc(self):
        path, manifest, _ = collect(self.root, input_path=self.input, observed_at="2026-11-01T01:20:00+01:00")
        self.assertEqual(path.name, "20261101T000000Z")
        self.assertEqual(manifest["observed_at"], "2026-11-01T00:20:00+00:00")

    def test_corrupt_existing_batch_is_never_overwritten(self):
        path, _, _ = collect(self.root, input_path=self.input)
        (path / "prices.json.gz").write_bytes(b"corrupt")
        with self.assertRaises(ValueError):
            collect(self.root, input_path=self.input)
        self.assertEqual((path / "prices.json.gz").read_bytes(), b"corrupt")

    def test_replay_conflict_same_hour_rejected(self):
        collect(self.root, input_path=self.input, observed_at="2026-11-01T00:00:00Z")
        changed = response()
        changed["data"]["item"]["steam"]["ask"] = 2
        self.input.write_bytes(json.dumps(changed).encode())
        with self.assertRaises(ValueError):
            collect(self.root, input_path=self.input, observed_at="2026-11-01T00:30:00Z")

    def test_source_conflict_rejected(self):
        collect(self.root, input_path=self.input)
        with self.assertRaises(ValueError):
            collect(self.root, "https://different.test", self.input)

    def test_invalid_response_and_http_failure_publish_nothing(self):
        with patch("src.collect_openskin.fetch_json", side_effect=RuntimeError("HTTP 429")):
            with self.assertRaises(RuntimeError):
                collect(self.root)
        self.assertFalse(self.root.exists())
        with patch("src.collect_openskin.fetch_json", return_value=(response(2), {}, self.wire)):
            with self.assertRaises(ValueError):
                collect(self.root)
        self.assertFalse(self.root.exists())

    def test_uncompressed_json_saved_as_gzip(self):
        self.input.write_bytes(json.dumps(self.payload).encode())
        path, manifest, _ = collect(self.root, input_path=self.input)
        self.assertEqual(json.loads(gzip.decompress((path / "prices.json.gz").read_bytes())), self.payload)
        self.assertNotEqual(manifest["wire_sha256"], manifest["stored_sha256"])

    def test_write_failure_leaves_no_published_batch(self):
        with patch("src.collect_openskin.Path.write_text", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                collect(self.root, input_path=self.input)
        self.assertEqual(list(self.root.rglob("manifest.json")), [])
        self.assertEqual(list(self.root.rglob(".incomplete-*")), [])

    def test_receipt_crossing_hour_keeps_request_start_slot(self):
        started = datetime(2026, 11, 1, 0, 59, 59, tzinfo=timezone.utc)
        recorded = datetime(2026, 11, 1, 1, 0, 4, tzinfo=timezone.utc)
        metadata = {"observed_at_utc": "2026-11-01T01:00:02+00:00"}
        with patch("src.collect_openskin.datetime") as clock, patch(
                "src.collect_openskin.fetch_json", return_value=(self.payload, metadata, self.wire)):
            clock.now.side_effect = [started, recorded]
            path, manifest, _ = collect(self.root)
        self.assertEqual(path.name, "20261101T000000Z")
        self.assertEqual(manifest["collection_hour"], path.name)
        self.assertEqual(manifest["observed_at"], metadata["observed_at_utc"])
        self.assertEqual(manifest["collection_started_at"], started.isoformat())
        self.assertEqual(manifest["recorded_at"], recorded.isoformat())
        self.assertEqual(verify_batch(path), manifest)

    def test_invalid_manifest_provenance_rejected(self):
        path, original, _ = collect(self.root, input_path=self.input)
        for change in ({"mode": "unknown"}, {"recorded_at": None},
                       {"collection_hour": "20261101T000000Z"},
                       {"http": {"wire_sha256": "0" * 64}},
                       {"mode": "live", "observed_at": None}):
            with self.subTest(change=change):
                (path / "manifest.json").write_text(json.dumps({**original, **change}), encoding="utf-8")
                with self.assertRaises(ValueError):
                    verify_batch(path)

    def test_legacy_manifest_remains_readable(self):
        path, manifest, _ = collect(self.root, input_path=self.input)
        manifest["schema_version"] = 1
        manifest.pop("collection_started_at")
        manifest.pop("collection_hour")
        (path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        self.assertEqual(verify_batch(path), manifest)
