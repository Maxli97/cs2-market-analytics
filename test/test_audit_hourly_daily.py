from contextlib import redirect_stderr, redirect_stdout
from datetime import date
import gzip
import hashlib
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from src.audit_hourly_daily import AuditError, audit, main
from src.hourly_sample import collect_daily
from src.openskin_bulk import MARKETS
from src.openskin_history import plan_history, request_id


ITEM = "StatTrak™ AK-47 | Redline (Field-Tested)"
SECOND = "AK-47 | Redline (Field-Tested)"
FIRST, LAST = date(2020, 1, 1), date(2020, 1, 3)
CATALOG = Path("fixture-catalog")


def _wire(req):
    data = {name: [] for name in req["items"]}
    if ITEM in data:
        data[ITEM] = [{"timestamp": "2020-01-01T02:00:00Z", "price": 5},
                      {"timestamp": "2020-01-01T01:00:00Z", "price": 4},
                      {"timestamp": "2020-01-01T00:00:00Z", "price": 4},
                      {"timestamp": "2020-01-02T00:00:00Z", "price": 0}]
    if SECOND in data and req["marketplace"] == "steam":
        data[SECOND] = [{"timestamp": "2020-01-03T23:00:00Z", "price": 731.105}]
    scope = {k: v for k, v in req.items() if k != "items"}
    return json.dumps({**scope, "count": len(data), "data": data}).encode()


def _write(path, body):
    blob = gzip.compress(body)
    path.write_bytes(blob)
    path.with_suffix(".gz.sha256").write_bytes(hashlib.sha256(blob).hexdigest().encode() + b"\n")


def _fixture(root, names):
    ordered = sorted(names, key=lambda name: hashlib.sha256(name.encode()).digest())
    for start in range(0, len(names), 500):
        folder = root / f"page-{start // 500:05d}"
        folder.mkdir(exist_ok=True)
        for market in MARKETS:
            req, = plan_history(ordered[start:start + 500], market, "hourly", FIRST.isoformat(), LAST.isoformat())
            payload = collect_daily(req, CATALOG, _wire)
            _write(folder / f"{market}.daily.json.gz", json.dumps(payload).encode())


class AuditHourlyTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        names = [ITEM, SECOND, "Empty"]
        self.catalog = self.enterContext(patch("src.audit_hourly_daily.load_catalog"))
        self.catalog.return_value = [{"name": name} for name in names]
        _fixture(self.root, names)
        self.path = self.root / "page-00000" / "steam.daily.json.gz"
        self.body = gzip.decompress(self.path.read_bytes())
        self.args = [str(CATALOG), FIRST.isoformat(), LAST.isoformat(), str(self.root)]

    def audit(self):
        return audit(CATALOG, FIRST, LAST, self.root)

    def reject(self, data):
        # Recompute the checksum so these tests exercise semantic validation.
        _write(self.path, json.dumps(data).encode())
        with self.assertRaises(AuditError):
            self.audit()

    def test_counts_sparse_dates_and_distinct_variants(self):
        summary = self.audit()
        totals = summary["totals"]
        self.assertEqual(summary["catalog_items"], 3)
        self.assertEqual(summary["items_with_data"], 2)
        self.assertEqual(summary["items_valid_all_markets"], 1)
        expected = dict(files=5, series=15, nonempty=6, empty=9, points=21, valid=16,
                        nonpositive=5, daily_rows=11, valid_days=6, missing_days=34)
        self.assertEqual({k: totals[k] for k in expected}, expected)
        self.assertEqual(totals["daily_bytes"], sum(p.stat().st_size for p in self.root.rglob("*.gz")))
        self.assertEqual(totals["by_date"]["2020-01-01"]["points"], 15)
        self.assertEqual(totals["by_date"]["2020-01-02"]["valid"], 0)
        self.assertEqual(totals["dates_without_valid"], ["2020-01-02"])
        self.assertEqual(summary["markets"]["buff"]["missing_dates"], ["2020-01-03"])

    def test_catalog_hash_partition_last_four_and_page_completeness(self):
        names = [f"variant {i}" for i in range(504)]
        _fixture(self.root, names)
        self.catalog.return_value = [{"name": name} for name in reversed(names)]
        result = self.audit()
        self.assertEqual((result["pages"], result["totals"]["series"]), (2, 2520))
        self.catalog.return_value[0]["name"] = "unexpected variant"
        with self.assertRaises(AuditError):
            self.audit()
        self.catalog.return_value[0]["name"] = names[-1]
        (self.root / "page-00002").mkdir()
        with self.assertRaises(AuditError):
            self.audit()

    def test_wrong_scope_missing_day_key_and_duplicate_json_keys(self):
        data = json.loads(self.body)
        data["request"]["items"].reverse()
        data["request_id"] = request_id(data["request"])
        self.reject(data)
        data = json.loads(self.body)
        data["days"].pop("Empty")
        self.reject(data)
        data = json.loads(self.body)
        data["days"][ITEM]["2020-01-04"] = data["days"][ITEM].pop("2020-01-01")
        self.reject(data)
        _write(self.path, self.body.replace(b'"hours": 3', b'"hours": 3, "hours": 3'))
        with self.assertRaisesRegex(AuditError, "Duplicate"):
            self.audit()

    def test_invalid_lineage_counters_and_reused_wire_digest(self):
        other = json.loads(gzip.decompress(self.path.with_name("buff.daily.json.gz").read_bytes()))
        for change in ({"wire_sha256": other["wire_sha256"]}, {"wire_sha256": "bad"},
                       {"request_id": "0" * 64}, {"catalog": "other"}, {"metric": "daily"},
                       {"received_utc": "2020-01-03T23:00:00Z"}, {"received_utc": "2021-01-01T12:00:00"},
                       {"received_utc": "9999-01-01T00:00:00Z"}, {"points": 0}, {"valid": True},
                       {"wire_bytes": 0}, {"seconds": float("nan")}):
            with self.subTest(change=change):
                self.reject({**json.loads(self.body), **change})

    def test_impossible_ohlc_and_inexact_mean(self):
        for change in ({"hours": 25}, {"hours": True}, {"valid": 4}, {"valid": -1}, {"low": "-1"},
                       {"high": "4"}, {"open": "NaN"}, {"mean": 4.33}, {"mean": "4.33333"},
                       {"high": "6"}, {"sum": "12", "mean": "4"}, {"unexpected": []}):
            with self.subTest(change=change):
                data = json.loads(self.body)
                data["days"][ITEM]["2020-01-01"].update(change)
                self.reject(data)
        data = json.loads(self.body)
        data["days"][ITEM]["2020-01-02"]["close"] = "0"
        self.reject(data)
        data = json.loads(self.body)
        data["days"][SECOND]["2020-01-03"]["high"] = "999"
        self.reject(data)

    def test_digest_file_and_archive_integrity(self):
        sidecar = self.path.with_suffix(".gz.sha256")
        original = sidecar.read_bytes()
        for value in (original.upper(), original.rstrip(), b"0" * 64 + b"\n"):
            sidecar.write_bytes(value)
            with self.assertRaises(AuditError):
                self.audit()
        sidecar.write_bytes(original)
        self.path.write_bytes(b"broken")
        with self.assertRaises(AuditError):
            self.audit()
        sidecar.unlink()
        with self.assertRaises(AuditError):
            self.audit()

    def test_cli_no_item_names_or_prices_in_success_or_failure(self):
        out = StringIO()
        with redirect_stdout(out):
            main(self.args)
        self.assertNotIn("Redline", out.getvalue())
        self.assertNotIn("731.105", out.getvalue())
        self.assertNotIn("by_date", json.loads(out.getvalue())["totals"])
        _write(self.path, b'{"Redline":731.105,"Redline":731.105}')
        err = StringIO()
        with redirect_stderr(err), self.assertRaises(SystemExit) as exit_info:
            main(self.args)
        self.assertEqual(exit_info.exception.code, 1)
        self.assertNotIn("Redline", err.getvalue())
        self.assertNotIn("731.105", err.getvalue())
