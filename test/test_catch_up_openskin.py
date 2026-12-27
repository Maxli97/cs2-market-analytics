from datetime import datetime, timedelta, timezone
import gzip
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.catch_up_openskin import stage_hours
from src.collect_openskin import collect


class CatchUpTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "bronze"
        self.out = self.root.parent / "stage"
        self.start = datetime.fromisoformat("2024-12-31T19:00:00-07:00")
        self.end = self.start + timedelta(hours=12)
        self.payload = {"count": 1, "updated_at": "2025-01-01T01:59:00Z", "data": {"A": {}}}
        self.wire = gzip.compress(json.dumps(self.payload).encode(), mtime=0)

    def make_slot(self, index, base_url="https://api.openskin.dev"):
        requested = (self.start + timedelta(hours=index)).astimezone(timezone.utc)
        received = requested + timedelta(seconds=4)
        with patch("src.collect_openskin.datetime") as clock, patch(
            "src.collect_openskin.fetch_json", return_value=(
                self.payload, {"observed_at_utc": received.isoformat()}, self.wire
            )
        ):
            clock.now.side_effect = [requested, received]
            return collect(self.root, base_url)[0]

    def catch_up(self):
        with patch("src.collect_openskin.fetch_json", side_effect=AssertionError("Unexpected API call")):
            return stage_hours(self.root, self.out, self.start.isoformat(), self.end.isoformat())

    def test_overnight_excludes_opening_hour_and_preserves_receipts(self):
        for index in reversed(range(13)):
            self.make_slot(index)
        self.assertEqual(self.catch_up(), {"staged": 12, "skipped": 0, "new_rows": 60, "missing": []})
        manifests = [json.loads(p.read_text(encoding="utf-8")) for p in self.out.glob("v1/*/manifest.json")]
        self.assertEqual(sorted(m["observed_at"] for m in manifests),
                         [f"2025-01-01T{hour:02d}:00:04+00:00" for hour in range(2, 14)])
        self.assertEqual(self.catch_up(), {"staged": 0, "skipped": 12, "new_rows": 0, "missing": []})

    def test_gap_then_late_batch(self):
        for index in range(12):
            if index != 1:
                self.make_slot(index)
        first = self.catch_up()
        self.assertEqual(first["missing"], ["20250101T030000Z"])
        self.assertEqual(first["staged"], 11)
        self.make_slot(1)
        self.assertEqual(self.catch_up(), {"staged": 1, "skipped": 11, "new_rows": 5, "missing": []})

    def test_restart_after_corruption_skips_verified_hours(self):
        self.make_slot(0)
        body = self.make_slot(1) / "prices.json.gz"
        body.write_bytes(b"bad")
        with self.assertRaisesRegex(ValueError, "integrity"):
            self.catch_up()
        self.assertEqual(body.read_bytes(), b"bad")
        body.write_bytes(self.wire)
        retried = self.catch_up()
        self.assertEqual((retried["skipped"], retried["staged"]), (1, 1))

    def test_replay_cannot_substitute_for_live_collection(self):
        fixture = self.root.parent / "fixture.gz"
        fixture.write_bytes(self.wire)
        collect(self.root, input_path=fixture, observed_at=self.start.isoformat())
        with self.assertRaisesRegex(ValueError, "live Bronze"):
            self.catch_up()
        self.assertFalse(self.out.exists())

    def test_wrong_hour_and_source_are_rejected_before_staging(self):
        batch = self.make_slot(1)
        batch.rename(batch.parent / "20250101T020000Z")
        with self.assertRaisesRegex(ValueError, "live Bronze"):
            self.catch_up()
        self.assertFalse(self.out.exists())
        self.root = self.root.parent / "other"
        self.make_slot(0, "https://other.invalid")
        with self.assertRaisesRegex(ValueError, "different source"):
            self.catch_up()
        self.assertFalse(self.out.exists())

    def test_invalid_windows(self):
        first, stop = self.start.isoformat(), self.end.isoformat()
        for start, end in [(first, first), (stop, first), ("2024-12-31T19:00:00", stop),
                           ("2024-12-31T19:01:00-07:00", stop), (first, "9999-01-01T00:00:00Z")]:
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                stage_hours(self.root, self.out, start, end)
