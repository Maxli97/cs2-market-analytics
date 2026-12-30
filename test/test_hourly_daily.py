"""Exercise the private day-only import with no network, model or database."""
from datetime import date
import gzip
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from src.hourly_daily import run
from src.hourly_sample import sample
from src.openskin_bulk import MARKETS
from src.openskin_raw import HTTPError


def response(req):
    body = {key: value for key, value in req.items() if key != "items"}
    point = {"timestamp": req["from"] + "T14:00:00Z", "price": 9.25}
    body.update(count=len(req["items"]), data={name: [point] for name in req["items"]})
    return gzip.compress(json.dumps(body).encode())


class HistoryImportTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.catalog = Path(root.name, "catalog")
        self.out = Path(root.name, "days")
        self.seed = Path(root.name, "seed")
        self.args = (self.catalog, date(2025, 12, 29), date(2026, 1, 27))
        self.items = [{"name": f"Item {i}"} for i in range(504)]
        loader = patch("src.hourly_sample.load_catalog", return_value=self.items)
        loader.start()
        self.addCleanup(loader.stop)
        quiet = patch("builtins.print")
        quiet.start()
        self.addCleanup(quiet.stop)

    def collect(self, transport, **kwargs):
        return run(*self.args, self.out, transport=transport, sleep=Mock(), **kwargs)

    def test_seed_reuse_replay_checksums_and_exact_tail(self):
        transport = Mock(side_effect=response)
        sample(*self.args, self.seed, transport=transport, sleep=Mock())
        self.assertEqual(transport.call_count, 5)
        transport.reset_mock()
        stats = self.collect(transport, seed=self.seed)
        self.assertEqual(stats["points"], 504 * 5)
        self.assertEqual(stats["daily"], 504 * 5)
        self.assertEqual(stats["reused"], 5)
        self.assertEqual(transport.call_count, 5)
        self.assertEqual([len(call.args[0]["items"]) for call in transport.call_args_list], [4]*5)
        for market in MARKETS:
            observed = set()
            for path in sorted(self.out.glob(f"page-*/{market}.daily.json.gz")):
                payload = path.read_bytes()
                digest = path.with_name(path.name + ".sha256").read_text().strip()
                self.assertEqual(hashlib.sha256(payload).hexdigest(), digest)
                data = json.loads(gzip.decompress(payload))
                self.assertFalse(set(data["days"]) & observed)
                self.assertNotIn("T14:00:00Z", str(data["days"]))
                self.assertNotIn("wire", data)
                observed.update(data["days"])
            self.assertEqual(observed, {row["name"] for row in self.items})
        transport.reset_mock()
        self.assertEqual(self.collect(transport)["reused"], 10)
        transport.assert_not_called()

    def test_interrupted_import_resumes_only_unfinished_requests(self):
        failed = Mock(side_effect=[response_for_empty_market(self.items), TimeoutError()])
        with self.assertRaises(TimeoutError):
            self.collect(failed)
        self.assertEqual(len(list(self.out.glob("page-*/*.daily.json.gz"))), 1)
        restarted = Mock(side_effect=response)
        result = self.collect(restarted)
        self.assertEqual(result["reused"], 1)
        self.assertEqual(restarted.call_count, 9)
        self.assertEqual(result["points"], 504 * 5 - 500)

    def test_rate_limit_stays_paused(self):
        transport = Mock(side_effect=HTTPError(429, "example", "600"))
        with self.assertRaises(HTTPError):
            self.collect(transport)
        pause = json.loads((self.out / "rate-limit.json").read_text())
        self.assertEqual(pause["retry_after"], "600")
        with self.assertRaises(RuntimeError):
            self.collect(transport)
        transport.assert_called_once()

    def test_recover_verified_pending_body_or_refetch_an_uncommitted_page(self):
        self.items[:] = self.items[:1]
        self.collect(response)
        directory = self.out / "page-00000"
        first, second, third = [directory / (market + ".daily.json.gz") for market in MARKETS[:3]]
        first.rename(first.with_name(first.name + ".pending"))
        second.rename(self.out / "archived-payload")
        third.rename(self.out / "incomplete-payload")
        third.with_name(third.name + ".pending").write_bytes(b"partial")
        transport = Mock(side_effect=response)
        result = self.collect(transport)
        self.assertEqual(result["reused"], 3)
        self.assertEqual([call.args[0]["marketplace"] for call in transport.call_args_list],
                         list(MARKETS[1:3]))
        self.assertEqual(len(list(directory.iterdir())), 10)
        self.assertEqual(len(list((self.out / "interrupted").iterdir())), 3)
        self.assertEqual(self.collect(Mock())["reused"], 5)

    def test_corrupted_or_mismatched_checkpoint_fails_closed(self):
        self.items[:] = self.items[:1]
        self.collect(response)
        checksum = self.out / "page-00000" / (MARKETS[0] + ".daily.json.gz.sha256")
        checksum.write_text("0" * 64, encoding="ascii")
        transport = Mock()
        with self.assertRaisesRegex(ValueError, "digest"):
            self.collect(transport)
        with self.assertRaisesRegex(ValueError, "Different"):
            run(self.catalog, self.args[1], date(2026, 1, 1), self.out, transport=transport)
        transport.assert_not_called()

    def test_invalid_window_and_space_guard(self):
        transport = Mock()
        with self.assertRaises(ValueError):
            run(self.catalog, self.args[1], date(2026, 1, 28), self.out, transport=transport)
        with patch("src.hourly_daily.shutil.disk_usage", return_value=Mock(free=1)):
            with self.assertRaises(RuntimeError):
                self.collect(transport)
        transport.assert_not_called()


def response_for_empty_market(items):
    ordered = sorted((row["name"] for row in items), key=lambda n: hashlib.sha256(n.encode()).digest())
    return json.dumps({"marketplace": MARKETS[0], "interval": "hourly", "from": "2025-12-29",
                       "to": "2026-01-27", "count": 500, "data": {n: [] for n in ordered[:500]}}).encode()
