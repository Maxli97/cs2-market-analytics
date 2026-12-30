from contextlib import contextmanager, nullcontext
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from src import load_candles as loader
from src.hourly_sample import _encode, collect_daily
from src.openskin_history import plan_history


NAMES = ["StatTrak™ AK-47 | Redline (Field-Tested)", "AK-47 | Redline (Field-Tested)"]


class Reader:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


class Database:
    """Only the loader protocol. PostgreSQL itself is checked separately on the host."""

    def __init__(self):
        self.names = NAMES
        self.complete = self.corrupt = self.rolled_back = False
        self.series = []
        self.batches = []

    @contextmanager
    def transaction(self):
        try:
            yield
        except Exception:
            self.rolled_back = True
            raise

    def execute(self, sql, params=()):
        if "advisory_xact_lock" in sql:
            return Reader([(True,)])
        if "SELECT market_hash_name FROM core" in sql:
            return [(name,) for name in self.names]
        if "FROM provider.candle_run" in sql:
            return Reader([(9, loader.FIRST, loader.LAST, loader.CATALOG.name, True)] if self.complete else [])
        if "INSERT INTO provider.candle_run" in sql:
            return Reader([(9,)])
        if "INSERT INTO provider.candle_batch" in sql:
            self.batches.append(params)
        elif "FROM provider.candle_batch" in sql:
            return Reader([(r[2], 1, *r[-4:]) for r in self.batches])
        elif "LEFT JOIN core.dim_item" in sql:
            return Reader([(m, 2, 2) for m in loader.MARKETS])
        elif "jsonb_each" in sql:
            return Reader([(m, 2, int(not self.corrupt), 1, 1) for m in loader.MARKETS])
        elif "UPDATE provider.candle_run" in sql:
            self.complete = True
        else:
            raise AssertionError("Unexpected SQL")

    def cursor(self):
        return self

    def copy(self, sql):
        return nullcontext(self)

    def write_row(self, row):
        self.series.append(row)


def _wire(request):
    scope = {key: value for key, value in request.items() if key != "items"}
    data = {NAMES[0]: [{"timestamp": "2026-11-29T00:00:00Z", "price": 0},
                       {"timestamp": "2026-11-29T23:00:00Z", "price": 1.001}], NAMES[1]: []}
    return json.dumps({**scope, "data": data, "count": 2}).encode()


class CandleTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "archive.zip"
        self.db = Database()
        files, manifest = {}, hashlib.sha256()
        for market in sorted(loader.MARKETS):
            request, = plan_history(NAMES, market, "hourly", loader.DATES[0], loader.DATES[-1])
            key = f"page-00000/{market}.daily.json.gz"
            files[key] = _encode(collect_daily(request, loader.CATALOG, _wire))
            sidecar = key + ".sha256"
            files[sidecar] = hashlib.sha256(files[key]).hexdigest().encode() + b"\n"
            manifest.update(sidecar.encode() + b" " + files[sidecar])
        self.files = files
        self.enterContext(patch.multiple(loader, ITEMS=2, PAGES=1, MANIFEST=manifest.hexdigest(),
                                        EXPECTED={m: (2, 1, 1, 1) for m in loader.MARKETS}))

    def write(self, files):
        with ZipFile(self.path, "w") as archive:
            for key, value in files.items():
                archive.writestr(key, value)
        return hashlib.sha256(self.path.read_bytes()).hexdigest()

    def test_publish_all_markets_and_reuse_repacked_archive(self):
        result = loader.load(self.db, self.path, self.write(self.files))
        self.assertEqual(result, dict(revision=9, reused=False, batches=5, series=10,
                                      hours=10, valid_hours=5, daily_rows=5, valid_days=5))
        self.assertTrue(self.db.complete)
        for _, _, _, name, body in self.db.series:
            samples = json.loads(body)
            if name == NAMES[0]:
                self.assertEqual(samples["2026-11-29"]["close"], "1.001")
            else:
                self.assertEqual(samples, {})
        digest = self.write(dict(reversed(self.files.items())))
        self.assertTrue(loader.load(self.db, self.path, digest)["reused"])
        self.assertEqual((len(self.db.batches), len(self.db.series)), (5, 10))

    def test_archive_digest_members_and_manifest_before_publication(self):
        self.write(self.files)
        with self.assertRaises(ValueError):
            loader.load(self.db, self.path, "0" * 64)
        key = next(iter(self.files))
        missing = self.files.copy()
        missing.pop(key)
        corrected = {**self.files, key: b"changed",
                     key + ".sha256": hashlib.sha256(b"changed").hexdigest().encode() + b"\n"}
        for files in (missing, {**self.files, "../other": b""}, {**self.files, key: b"changed"}, corrected):
            with self.assertRaises(ValueError):
                loader.load(self.db, self.path, self.write(files))
        self.assertFalse(self.db.complete)
        self.assertEqual(self.db.batches, [])

    def test_catalog_mismatch_rolls_back(self):
        self.db.names = [NAMES[0], "Different"]
        with self.assertRaises(ValueError):
            loader.load(self.db, self.path, self.write(self.files))
        self.assertTrue(self.db.rolled_back)
        self.assertFalse(self.db.complete)

    def test_stored_hours_reconciled_before_completion_and_on_replay(self):
        digest = self.write(self.files)
        self.db.corrupt = True
        with self.assertRaisesRegex(ValueError, "totals"):
            loader.load(self.db, self.path, digest)
        self.assertTrue(self.db.rolled_back)
        self.assertFalse(self.db.complete)
        self.db.complete = True
        with self.assertRaisesRegex(ValueError, "totals"):
            loader.load(self.db, self.path, digest)

    def test_market_totals_are_pinned_independently(self):
        loader.EXPECTED["buff"] = (2, 1, 1, 0)
        with self.assertRaisesRegex(ValueError, "market counts"):
            loader.load(self.db, self.path, self.write(self.files))
        self.assertTrue(self.db.rolled_back)
        self.assertFalse(self.db.complete)
