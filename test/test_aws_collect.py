import copy
from datetime import datetime, timezone
import gzip
import io
import json
import unittest
from unittest.mock import Mock, patch

from src.aws_collect import collect_s3, run_scheduled
from src.collect_openskin import digest
from src.openskin_raw import HTTPError


class S3Error(Exception):
    def __init__(self, code):
        self.response = {"Error": {"Code": code}}


class MemoryS3:
    def __init__(self):
        self.objects = {}
        self.puts = []
        self.fail_manifest = False
        self.on_raw_put = None

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise S3Error("NoSuchKey")
        body, metadata = self.objects[Key]
        return {"Body": io.BytesIO(body), "Metadata": metadata, "ContentLength": len(body)}

    def put_object(self, **request):
        self.puts.append(request)
        key = request["Key"]
        if self.fail_manifest and key.endswith("manifest.json"):
            raise S3Error("InternalError")
        if self.on_raw_put and key.endswith("prices.json.gz"):
            callback, self.on_raw_put = self.on_raw_put, None
            callback()
        if key in self.objects:
            if request.get("IfNoneMatch") == "*":
                raise S3Error("PreconditionFailed")
            raise AssertionError("Overwrite attempted")
        self.objects[key] = (request["Body"], request.get("Metadata", {}))


class AWSCollectorTests(unittest.TestCase):
    def setUp(self):
        self.s3 = MemoryS3()
        self.start = datetime(2020, 1, 1, 0, 59, 59, tzinfo=timezone.utc)
        self.event = {"time": "2020-01-01T00:00:00Z"}
        self.payload = {"count": 1, "updated_at": "2020-01-01T00:58:00Z", "data": {"item": {}}}
        self.wire = gzip.compress(json.dumps(self.payload).encode(), mtime=0)
        self.metadata = {"observed_at_utc": "2020-01-01T01:00:02Z", "wire_bytes": len(self.wire),
                         "wire_sha256": digest(self.wire), "http_status": 200}
        self.fetch = Mock(return_value=(self.payload, self.metadata, self.wire))

    def collect(self, **kwargs):
        return collect_s3(self.s3, "test-bucket", kwargs.pop("event", self.event),
                          kwargs.pop("now", self.start), kwargs.pop("fetcher", self.fetch), **kwargs)

    def test_publish_schema_two_preserves_start_hour_and_receipt(self):
        result = self.collect()
        self.assertEqual(result, {"hour": "20200101T000000Z", "items": 1, "skipped": False, "recovered": False})
        self.assertEqual(len(self.s3.puts), 2)
        self.assertTrue(all(put["IfNoneMatch"] == "*" for put in self.s3.puts))
        manifest_key = next(key for key in self.s3.objects if key.endswith("manifest.json"))
        manifest = json.loads(self.s3.objects[manifest_key][0])
        self.assertEqual(manifest["schema_version"], 2)
        self.assertEqual(manifest["observed_at"], "2020-01-01T01:00:02+00:00")
        self.assertEqual(manifest["collection_started_at"], self.start.isoformat())
        raw_key = manifest_key.replace("manifest.json", "prices.json.gz")
        self.assertEqual(self.s3.objects[raw_key][0], self.wire)

    def test_repeat_after_hour_verifies_without_fetch_or_writes(self):
        self.collect()
        next_hour = datetime(2020, 1, 1, 2, tzinfo=timezone.utc)
        result = self.collect(now=next_hour)
        self.assertTrue(result["skipped"])
        self.assertEqual(self.fetch.call_count, 1)
        self.assertEqual(len(self.s3.puts), 2)

    def test_raw_only_crash_recovers_exact_manifest_after_hour(self):
        self.s3.fail_manifest = True
        with self.assertRaises(S3Error):
            self.collect()
        raw_before = copy.deepcopy(self.s3.objects)
        self.s3.fail_manifest = False
        result = self.collect(now=datetime(2020, 1, 1, 2, tzinfo=timezone.utc))
        self.assertTrue(result["recovered"])
        self.assertEqual(self.fetch.call_count, 1)
        for key, value in raw_before.items():
            self.assertEqual(self.s3.objects[key], value)

    def test_concurrent_raw_winner_is_used_without_overwrite(self):
        winner_s3 = MemoryS3()
        collect_s3(winner_s3, "test-bucket", self.event, self.start, self.fetch)
        raw_key = next(key for key in winner_s3.objects if key.endswith("prices.json.gz"))
        self.s3.on_raw_put = lambda: self.s3.objects.update({raw_key: winner_s3.objects[raw_key]})
        result = self.collect()
        self.assertTrue(result["recovered"])
        self.assertEqual(self.s3.objects[raw_key], winner_s3.objects[raw_key])

    def test_rate_limit_stops_once_with_no_s3_writes(self):
        fail = Mock(side_effect=HTTPError(429, "https://example.test", "60"))
        with self.assertRaises(HTTPError):
            self.collect(fetcher=fail)
        fail.assert_called_once()
        self.assertFalse(self.s3.objects)

    def test_scheduled_rate_limit_pauses_next_invocation(self):
        with patch("src.aws_collect.fetch_json", side_effect=HTTPError(429, "https://example.test", "60")) as fetch:
            with self.assertRaises(HTTPError):
                run_scheduled(self.s3, "test-bucket", {})
            with self.assertRaisesRegex(RuntimeError, "paused"):
                run_scheduled(self.s3, "test-bucket", {})
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual([put["Key"] for put in self.s3.puts], ["openskin/control/rate-limited.json"])
            self.assertEqual(self.s3.puts[0]["IfNoneMatch"], "*")
            self.assertEqual(json.loads(self.s3.puts[0]["Body"])["retry_after"], "60")

    def test_rendered_lambda_matches_source_and_replays(self):
        from infra.build_bronze import ROOT, bronze, budget
        for name, expected in (("bronze", bronze()), ("budget", budget())):
            template = json.loads((ROOT / "infra" / f"cs2-{name}.json").read_text(encoding="utf-8"))
            self.assertEqual(template, expected)
        function = bronze()["Resources"]["Collector"]["Properties"]
        module = {}
        exec(compile(function["Code"]["ZipFile"], "index.py", "exec"), module)
        result = module["collect_s3"](self.s3, "test-bucket", self.event, self.start, self.fetch)
        self.assertEqual(result["items"], 1)
        self.assertTrue(self.collect()["skipped"])

    def test_missing_old_slot_is_never_filled_with_current_prices(self):
        with self.assertRaisesRegex(ValueError, "historical slot"):
            self.collect(now=datetime(2020, 1, 1, 2, tzinfo=timezone.utc))
        self.fetch.assert_not_called()

    def test_corrupt_raw_or_manifest_never_overwritten(self):
        self.collect()
        key = next(key for key in self.s3.objects if key.endswith("prices.json.gz"))
        original, metadata = self.s3.objects[key]
        self.s3.objects[key] = (b"corrupt", metadata)
        with self.assertRaises(ValueError):
            self.collect()
        self.assertEqual(self.s3.objects[key][0], b"corrupt")
        self.assertEqual(len(self.s3.puts), 2)
        self.s3.objects[key] = (original, metadata)
        manifest_key = key.replace("prices.json.gz", "manifest.json")
        self.s3.objects[manifest_key] = (b"{}", {})
        with self.assertRaisesRegex(ValueError, "differs"):
            self.collect()

    def test_manifest_only_batch_and_missing_recovery_metadata_fail_closed(self):
        self.s3.objects["openskin/prices/20200101T000000Z/manifest.json"] = (b"{}", {})
        with self.assertRaisesRegex(ValueError, "no immutable raw"):
            self.collect()
        self.s3.objects.clear()
        self.s3.objects["openskin/prices/20200101T000000Z/prices.json.gz"] = (self.wire, {})
        with self.assertRaisesRegex(ValueError, "provenance"):
            self.collect()
        self.fetch.assert_not_called()

    def test_access_denied_propagates_without_fetch(self):
        self.s3.get_object = Mock(side_effect=S3Error("AccessDenied"))
        with self.assertRaises(S3Error):
            self.collect()
        self.fetch.assert_not_called()
