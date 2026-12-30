"""Exercise the rolling worker with synthetic OpenSkin wire data and no database."""
from datetime import date, datetime, timedelta, timezone
import gzip
import hashlib
import json
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

from src import rolling_daily as worker
from src.openskin_bulk import MARKETS
from src.openskin_history import request_id
from src.openskin_raw import HTTPError


TARGET = date(2026, 12, 29)
DAY = timedelta(days=1)
FIRST = TARGET - 2 * DAY
NAMES = ["AK-47 | Redline (Field-Tested)", "StatTrak™ AK-47 | Redline (Field-Tested)"]


def wire(req, *, price=7, missing=False):
    scope = {key: req[key] for key in ("interval", "marketplace", "from", "to")}
    data = {name: [] for name in req["items"]}
    points = data[req["items"][0]]
    if req["interval"] == "hourly":
        points.extend([{"timestamp": req["from"] + "T22:00:00Z", "price": price},
                       {"timestamp": req["from"] + "T00:00:00Z", "price": 1},
                       {"timestamp": req["from"] + "T23:00:00Z", "price": 0}])
    else:
        points.append({"timestamp": req["from"] + "T00:00:00Z", "price": price,
                       "volume": 11, "volume_24h": 15})
    if missing:
        data.pop(req["items"][-1])
    return gzip.compress(json.dumps(dict(scope, count=len(data), data=data)).encode(), mtime=0)


class RollingPlanTests(unittest.TestCase):
    def test_target_must_be_a_closed_utc_date(self):
        for value in (TARGET, TARGET + DAY, datetime(2026, 1, 1, tzinfo=timezone.utc),
                      "2026-12-27", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                worker.fetch_start(value, None, TARGET)

    def test_corrections_missed_days_and_rolling_month_bound(self):
        for age, span in ((-1, None), (0, None), (1, 3), (2, 3), (3, 3),
                          (6, 6), (29, 29), (30, 30), (80, 30), (None, 30)):
            previous = None if age is None else TARGET - age * DAY
            expected = None if span is None else TARGET - (span - 1) * DAY
            with self.subTest(age=age):
                self.assertEqual(worker.fetch_start(TARGET, previous, TARGET + DAY), expected)

    def test_entire_catalog_once_per_market_and_interval(self):
        names = [f"variant-{i:05d}" for i in range(47004)]
        seen = set()
        for page, req in worker.requests_for(names, FIRST, TARGET):
            key = (page, req["marketplace"], req["interval"])
            self.assertNotIn(key, seen)
            seen.add(key)
            self.assertEqual(req["items"], names[page * 500:(page + 1) * 500])
            self.assertEqual((req["from"], req["to"]), ("2026-12-27", "2026-12-29"))
        self.assertEqual(len(seen), 950)
        self.assertEqual(seen, {(page, market, kind) for page in range(95)
                                for market in MARKETS for kind in ("hourly", "daily")})
        for invalid in ([], ["a", "a"]):
            with self.assertRaises(ValueError):
                list(worker.requests_for(invalid, FIRST, TARGET))

    def test_resume_uses_the_saved_catalog_and_fetch_window(self):
        db = MagicMock()
        frozen = (8, TARGET - 5 * DAY, NAMES)
        db.execute.return_value.fetchone.side_effect = [(TARGET - DAY,), frozen]
        self.assertEqual(worker._plan(db, TARGET, TARGET + DAY), frozen)
        self.assertEqual(db.execute.call_count, 2)

    def test_hourly_candles_and_native_daily_are_never_interchanged(self):
        (_, hourly), (_, daily), *_ = worker.requests_for(NAMES, FIRST, TARGET)
        for req, other in ((hourly, daily), (daily, hourly)):
            body = wire(req)
            identity, digest, summary_hash, text = worker.summarize(req, body)
            self.assertEqual(identity, request_id(req))
            self.assertEqual(digest, hashlib.sha256(body).hexdigest())
            self.assertEqual(summary_hash, hashlib.sha256(text.encode()).hexdigest())
            result = json.loads(text)
            self.assertEqual(result[NAMES[1]], {})
            value = result[NAMES[0]][FIRST.isoformat()]
            if req["interval"] == "hourly":
                self.assertEqual(value, dict(hours=3, valid=2, open="1", high="7", low="1",
                                             close="7", sum="8", mean="4"))
            else:
                self.assertEqual(value, ["7", 11, 15])
            with self.assertRaises(ValueError):
                worker.summarize(other, body)
            with self.assertRaises(ValueError):
                worker.summarize(req, wire(req, missing=True))
            corrected = worker.summarize(req, wire(req, price=13))
            self.assertEqual(identity, corrected[0])
            self.assertNotEqual(digest, corrected[1])
            self.assertNotEqual(summary_hash, corrected[2])
            revised = json.loads(corrected[3])[NAMES[0]][FIRST.isoformat()]
            self.assertEqual(revised["close"] if req is hourly else revised[0], "13")


class Checkpoints:
    """Minimal autocommit store. Reject duplicate commits and unexpected operations."""
    def __init__(self):
        self.saved = {}
        self.pause = None

    def execute(self, sql, params=()):
        if "FROM provider.roll_batch" in sql:
            return [(*key, values[0]) for key, values in self.saved.items()]
        if "FROM provider.pause" in sql:
            return Mock(fetchone=Mock(return_value=self.pause))
        if "INSERT INTO provider.pause" in sql:
            self.pause = params
        elif "INSERT INTO provider.roll_batch" in sql:
            key = params[1:4]
            if key in self.saved:
                raise AssertionError("Duplicate request")
            self.saved[key] = params[4:]
        else:
            raise AssertionError("Unexpected SQL")


class RollingCollectionTests(unittest.TestCase):
    def setUp(self):
        self.db = Checkpoints()
        self.wait = Mock()
        self.disk = self.enterContext(patch.object(worker.shutil, "disk_usage"))
        self.disk.return_value.free = 20 * 1024**3

    def collect(self, transport):
        return worker.collect(self.db, 8, FIRST, TARGET, NAMES, transport=transport, sleep=self.wait)

    def test_resume_fetches_only_missing_batches_then_replays_without_network(self):
        first = next(worker.requests_for(NAMES, FIRST, TARGET))[1]
        with self.assertRaises(TimeoutError):
            self.collect(Mock(side_effect=[wire(first), TimeoutError()]))
        self.assertEqual(len(self.db.saved), 1)
        transport = Mock(side_effect=wire)
        self.assertEqual(self.collect(transport), (9, 1))
        self.assertEqual(transport.call_count, 9)
        self.assertEqual(self.collect(transport), (0, 10))
        self.assertEqual(transport.call_count, 9)
        self.assertEqual(self.wait.call_count, 11)
        for page, req in worker.requests_for(NAMES, FIRST, TARGET):
            row = self.db.saved[page, req["marketplace"], req["interval"]]
            self.assertEqual((row[0], row[1], row[3], row[4]), worker.summarize(req, wire(req)))
            self.assertEqual(row[2].utcoffset(), timedelta(0))

    def test_429_persists_pause_and_blocks_retry(self):
        transport = Mock(side_effect=HTTPError(429, "example", "600"))
        with self.assertRaises(HTTPError):
            self.collect(transport)
        self.assertEqual(self.db.pause, ("600",))
        with self.assertRaisesRegex(RuntimeError, "paused"):
            self.collect(transport)
        transport.assert_called_once()
        self.wait.assert_called_once_with(2)
        self.assertFalse(self.db.saved)

    def test_incomplete_response_and_disk_limit_do_not_checkpoint(self):
        with self.assertRaises(ValueError):
            self.collect(lambda req: wire(req, missing=True))
        self.disk.return_value.free = 1
        transport = Mock()
        with self.assertRaisesRegex(RuntimeError, "disk"):
            self.collect(transport)
        transport.assert_not_called()
        self.assertFalse(self.db.saved)

    def test_mismatched_and_unplanned_checkpoints_are_rejected(self):
        self.collect(wire)
        self.db.saved[1, "steam", "daily"] = ("extra",)
        transport = Mock()
        with self.assertRaisesRegex(ValueError, "Unplanned"):
            self.collect(transport)
        self.db.saved[0, MARKETS[0], "hourly"] = ("changed",)
        with self.assertRaisesRegex(ValueError, "Frozen"):
            self.collect(transport)
        transport.assert_not_called()

    def test_failed_collection_never_publishes_and_releases_lock(self):
        db, publish = MagicMock(autocommit=True), Mock()
        db.execute.return_value.fetchone.return_value = (True,)
        self.enterContext(patch.dict(sys.modules, {"src.publish_rolling": SimpleNamespace(publish=publish)}))
        self.enterContext(patch.object(worker, "_plan", return_value=(8, FIRST, NAMES)))
        self.enterContext(patch("builtins.print"))
        collect = self.enterContext(patch.object(worker, "collect", side_effect=TimeoutError()))
        with self.assertRaises(TimeoutError):
            worker.run_daily(db, TARGET)
        publish.assert_not_called()
        self.assertIn("pg_advisory_unlock", db.execute.call_args.args[0])
        collect.side_effect = None
        collect.return_value = (9, 1)
        worker.run_daily(db, TARGET)
        publish.assert_called_once_with(db, 8)
        self.assertIn("pg_advisory_unlock", db.execute.call_args.args[0])
