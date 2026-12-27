import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.openskin_catalog import download_catalog, load_catalog, reconcile_catalog, validate_page


def item(name, stattrak=False, souvenir=False, kind="weapon"):
    return {"name": name, "is_stattrak": stattrak, "is_souvenir": souvenir, "type": kind}


def response(rows, page=1, total=None, limit=2):
    payload = {"page": page, "limit": limit, "total": len(rows) if total is None else total, "data": rows}
    return payload, {"http_status": 200}, json.dumps(payload).encode()


class CatalogTests(unittest.TestCase):
    def test_rejects_wrong_page_total_and_boolean_counters(self):
        payload = response([item("A")])[0]
        for field, value in (("page", True), ("limit", 1), ("total", True), ("total", -1)):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                validate_page({**payload, field: value}, 1, 2)
        with self.assertRaises(ValueError):
            validate_page(payload, 1, 2, total=3)

    def test_rejects_truncated_page_duplicates_and_non_boolean_flags(self):
        for rows in ([item("A")], [item("A"), item("A")], [item("A", stattrak=1), item("B")]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                validate_page(response(rows, total=3)[0], 1, 2)

    def test_reconciliation_preserves_source_flags_and_differences(self):
        rows = [item("StatTrak\u2122 Swap Tool", kind="tool"),
                item("Souvenir Package", kind="case"), item("Souvenir Rifle", souvenir=True),
                item("Regular", stattrak=True)]
        result = reconcile_catalog(rows, ["Regular", "Bulk only"])
        self.assertEqual(result["counts"]["stattrak"], {"metadata_true": 1, "name_match": 1})
        self.assertEqual(result["difference_types"]["souvenir"], {"case": 1})
        self.assertEqual(result["bulk_only_names"], ["Bulk only"])
        self.assertFalse(result["bulk_name_sets_match"])
        self.assertFalse(rows[0]["is_stattrak"])

    def test_complete_serial_download_replays_and_detects_tampering(self):
        responses = iter([response([item("A"), item("B")], total=3),
                          response([item("C")], page=2, total=3)])
        urls = []

        def fetch(url):
            urls.append(url)
            return next(responses)

        with tempfile.TemporaryDirectory() as folder, patch("src.openskin_catalog.time.sleep") as sleep:
            target = download_catalog(folder, limit=2, fetcher=fetch)
            self.assertEqual([row["name"] for row in load_catalog(target)], ["A", "B", "C"])
            self.assertEqual(len(urls), 2)
            self.assertIn("page=2", urls[-1])
            sleep.assert_called_once_with(2.0)
            (target / "page_00001.body").write_bytes(b"tampered")
            with self.assertRaises(ValueError):
                load_catalog(target)

    def test_failed_page_does_not_publish_and_retains_raw_evidence(self):
        replies = iter([response([item("A"), item("B")], total=3),
                        response([item("A")], page=2, total=3)])
        with tempfile.TemporaryDirectory() as folder, patch("src.openskin_catalog.time.sleep"):
            with self.assertRaisesRegex(ValueError, "across pages"):
                download_catalog(folder, limit=2, fetcher=lambda url: next(replies))
            entries = list(Path(folder).iterdir())
            self.assertEqual(len(entries), 1)
            self.assertTrue(entries[0].name.startswith(".incomplete-"))
            manifest = json.loads((entries[0] / "manifest.json").read_text())
            self.assertFalse(manifest["complete"])
            self.assertEqual(len(manifest["pages"]), 2)
            self.assertTrue((entries[0] / "page_00002.body").exists())

    def test_http_failure_stops_without_retry(self):
        calls = []

        def fail(url):
            calls.append(url)
            raise RuntimeError("HTTP 429")

        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(RuntimeError, "429"):
                download_catalog(folder, fetcher=fail)
            self.assertEqual(len(calls), 1)

    def test_invalid_delay_or_limit_makes_no_request(self):
        with tempfile.TemporaryDirectory() as folder:
            for kwargs in ({"delay": 0.5}, {"delay": float("nan")}, {"limit": True}, {"limit": 501}):
                with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                    download_catalog(folder, **kwargs)

    def test_replay_rejects_missing_pages_and_path_traversal(self):
        with tempfile.TemporaryDirectory() as folder:
            target = download_catalog(folder, limit=2, fetcher=lambda url: response([item("A")]))
            path = target / "manifest.json"
            manifest = json.loads(path.read_text())
            manifest["pages"][0]["file"] = "../other.body"
            path.write_text(json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, "filename"):
                load_catalog(target)
            manifest["pages"] = []
            path.write_text(json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, "manifest"):
                load_catalog(target)

    def test_replay_rejects_stale_flag_summary_and_response_digest(self):
        with tempfile.TemporaryDirectory() as folder:
            target = download_catalog(folder, limit=2, fetcher=lambda url: response([item("A")]))
            path = target / "manifest.json"
            original = json.loads(path.read_text())
            changed = json.loads(json.dumps(original))
            changed["reconciliation"]["counts"]["souvenir"]["metadata_true"] = 1
            path.write_text(json.dumps(changed))
            with self.assertRaisesRegex(ValueError, "reconciliation"):
                load_catalog(target)
            original["pages"][0]["response"]["wire_sha256"] = "0" * 64
            path.write_text(json.dumps(original))
            with self.assertRaisesRegex(ValueError, "provenance"):
                load_catalog(target)

    def test_failed_persisted_verification_never_publishes_complete_batch(self):
        with tempfile.TemporaryDirectory() as folder, patch(
                "src.openskin_catalog.load_catalog", side_effect=ValueError("disk verification failed")):
            with self.assertRaisesRegex(ValueError, "disk verification"):
                download_catalog(folder, limit=2, fetcher=lambda url: response([item("A")]))
            entries = list(Path(folder).iterdir())
            self.assertEqual(len(entries), 1)
            self.assertTrue(entries[0].name.startswith(".incomplete-"))
            manifest = json.loads((entries[0] / "manifest.json").read_text())
            self.assertFalse(manifest["complete"])
            self.assertEqual(manifest["error"], "disk verification failed")


if __name__ == "__main__":
    unittest.main()
