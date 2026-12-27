from datetime import datetime, timezone
import gzip
import io
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from src.aws_collect import SOURCE_URL
from src.collect_openskin import digest
from src.stage_openskin import source_identity
from src.sync_bronze import sync_bronze


def batch(hour):
    stamp = datetime.strptime(hour, "%Y%m%dT%H0000Z").replace(tzinfo=timezone.utc).isoformat()
    payload = {"count": 1, "updated_at": stamp, "data": {"Example": {"steam": {"ask": 1}}}}
    raw = gzip.compress(json.dumps(payload).encode(), mtime=0)
    manifest = {"schema_version": 2, "source_url": SOURCE_URL, "mode": "live", "collection_hour": hour,
                "collection_started_at": stamp, "observed_at": stamp, "recorded_at": stamp, "input_path": None,
                "wire_sha256": digest(raw), "wire_bytes": len(raw), "stored_sha256": digest(raw),
                "stored_bytes": len(raw), "validation": {"count": 1, "source_updated_at": stamp,
                "market_objects": {"steam": 1, "skinport": 0, "buff": 0, "youpin": 0, "csfloat": 0}},
                "http": None}
    return manifest, raw


class FakeS3:
    def __init__(self, hours):
        self.objects = {}
        self.gets = []
        self.pages = []
        for hour in hours:
            manifest, raw = batch(hour)
            prefix = f"openskin/prices/{hour}/"
            self.objects[prefix + "manifest.json"] = json.dumps(manifest).encode()
            self.objects[prefix + "prices.json.gz"] = raw
            self.pages.append({"Contents": [{"Key": prefix + "manifest.json"}, {"Key": prefix + "prices.json.gz"}]})
        self.paginator = Mock()
        self.paginator.paginate.return_value = self.pages

    def get_paginator(self, operation):
        assert operation == "list_objects_v2"
        return self.paginator

    def get_object(self, Bucket, Key):
        self.gets.append(Key)
        body = self.objects[Key]
        return {"Body": io.BytesIO(body), "ContentLength": len(body)}


def connection(rows=()):
    conn = Mock()
    cursor = conn.cursor.return_value.__enter__ = Mock()
    cursor.return_value.fetchall.return_value = list(rows)
    conn.cursor.return_value.__exit__ = Mock(return_value=False)
    return conn


def published_row(hour):
    manifest, _ = batch(hour)
    return hour, source_identity(manifest), manifest["stored_sha256"], f"s3://bucket/openskin/prices/{hour}/prices.json.gz"


class SyncBronzeTests(unittest.TestCase):
    def setUp(self):
        self.hours = ["20200101T000000Z", "20200101T010000Z", "20200101T020000Z"]
        self.s3 = FakeS3(self.hours)
        self.connection = connection()

    def test_paginated_oldest_first_cap_and_persistent_s3_lineage(self):
        visited = []
        temporary_paths = []

        def loader(stage, conn):
            self.assertIs(conn, self.connection)
            stage = Path(stage)
            temporary_paths.append(stage)
            manifest = json.loads((stage / "manifest.json").read_text())
            hour = manifest["collection_hour"]
            visited.append(hour)
            self.assertEqual(manifest["raw_location"], f"s3://bucket/openskin/prices/{hour}/prices.json.gz")
            self.assertEqual(manifest["row_count"], 5)
            return {"skipped": False}

        with patch("src.sync_bronze.load_stage", side_effect=loader):
            result = sync_bronze(self.s3, self.connection, "bucket", max_batches=2)
        self.assertEqual(visited, self.hours[:2])
        self.assertEqual(result["published"], 2)
        self.assertEqual(result["remaining"], 1)
        self.assertEqual(result["errors"], [])
        self.assertTrue(all(not path.exists() for path in temporary_paths))
        self.s3.paginator.paginate.assert_called_once_with(Bucket="bucket", Prefix="openskin/prices/")

    def test_existing_batches_skip_raw_reads_and_audit_latest_manifest(self):
        self.connection = connection([published_row(hour) for hour in self.hours])
        with patch("src.sync_bronze.load_stage") as loader:
            result = sync_bronze(self.s3, self.connection, "bucket")
        self.assertEqual(result["skipped"], 3)
        self.assertEqual(self.s3.gets, [f"openskin/prices/{self.hours[-1]}/manifest.json"])
        loader.assert_not_called()

    def test_explicit_range_reports_gaps_and_audits_all_existing_in_range(self):
        self.s3 = FakeS3([self.hours[0], self.hours[2]])
        self.connection = connection([published_row(self.hours[0]), published_row(self.hours[2])])
        result = sync_bronze(self.s3, self.connection, "bucket", start="2020-01-01T00:00:00Z", end="2020-01-01T03:00:00Z")
        self.assertEqual(result["missing_hours"], [self.hours[1]])
        self.assertEqual(len(self.s3.gets), 2)
        self.assertEqual(result["failed"], 0)

    def test_published_sha_conflict_reported_without_download_or_load(self):
        row = list(published_row(self.hours[-1]))
        row[2] = "0" * 64
        self.connection = connection([published_row(hour) for hour in self.hours[:-1]] + [tuple(row)])
        with patch("src.sync_bronze.load_stage") as loader:
            result = sync_bronze(self.s3, self.connection, "bucket")
        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["errors"][0]["hour"], self.hours[-1])
        self.assertEqual(result["skipped"], 2)
        loader.assert_not_called()

    def test_corrupt_batch_does_not_block_later_batches(self):
        self.s3.objects[f"openskin/prices/{self.hours[0]}/prices.json.gz"] = b"corrupt"
        with patch("src.sync_bronze.load_stage", return_value={"skipped": False}) as loader:
            result = sync_bronze(self.s3, self.connection, "bucket")
        self.assertEqual(result["published"], 2)
        self.assertEqual(result["remaining"], 1)
        self.assertEqual(result["failed"], 1)
        self.assertEqual(loader.call_count, 2)
        self.connection.rollback.assert_called_once()

    def test_load_failure_cleans_temp_and_later_batch_continues(self):
        paths = []

        def load(stage, conn):
            paths.append(Path(stage))
            if len(paths) == 1:
                raise RuntimeError("database unavailable with a secret that must not be logged")
            return {"skipped": False}

        with patch("src.sync_bronze.load_stage", side_effect=load):
            result = sync_bronze(self.s3, self.connection, "bucket")
        self.assertTrue(all(not path.exists() for path in paths))
        self.assertEqual(result["published"], 2)
        self.assertEqual(result["errors"], [{"hour": self.hours[0], "error": "RuntimeError"}])

    def test_schema_source_or_key_mismatch_fails_before_stage(self):
        for change in ({"schema_version": 1}, {"source_url": "https://other.test"}, {"collection_hour": self.hours[1]}):
            with self.subTest(change=change):
                s3 = FakeS3([self.hours[0]])
                key = f"openskin/prices/{self.hours[0]}/manifest.json"
                manifest = json.loads(s3.objects[key])
                s3.objects[key] = json.dumps({**manifest, **change}).encode()
                with patch("src.sync_bronze.stage_batch") as stage:
                    result = sync_bronze(s3, self.connection, "bucket")
                self.assertEqual(result["failed"], 1)
                stage.assert_not_called()

    def test_empty_range_reports_missing_hours_and_exclusive_end(self):
        result = sync_bronze(FakeS3([]), self.connection, "bucket", start="2020-01-01T00:00:00Z", end="2020-01-01T02:00:00Z")
        self.assertEqual(result["missing_hours"], self.hours[:2])
        self.assertEqual(result["discovered"], 0)

    def test_invalid_hour_range_and_caps_rejected_before_io(self):
        for kwargs in ({"start": "2020-01-01T00:01:00Z"}, {"max_batches": 0},
                       {"max_batches": True}, {"start": "2020-01-02T00:00:00Z", "end": "2020-01-01T00:00:00Z"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                sync_bronze(self.s3, self.connection, "bucket", **kwargs)
        self.connection.cursor.assert_not_called()
