from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import gzip
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from src.hourly_sample import daily_rollup, sample
from src.openskin_bulk import MARKETS
from src.openskin_history import plan_history, request_id


ITEM = "StatTrak™ AK-47 | Redline (Field-Tested)"
OTHER = "AK-47 | Redline (Field-Tested)"


def point(timestamp, price):
    return {"timestamp": timestamp, "price": price, "volume": None, "volume_24h": 17}


def response(request, points, other=()):
    scope = {key: value for key, value in request.items() if key != "items"}
    return json.dumps({**scope, "count": 2, "data": {ITEM: points, OTHER: other}}).encode()


class HourlySampleTests(unittest.TestCase):
    def setUp(self):
        self.request, = plan_history([ITEM, OTHER], "steam", "hourly", "2026-01-01", "2026-01-03")

    def test_utc_order_and_gaps_preserve_variant_identity(self):
        points = [
            point("2026-01-03T00:00:00Z", 21),
            point("2026-01-01T23:00:00Z", 0),
            point("2026-01-01T11:00:00Z", 10),
            point("2026-01-02T00:00:00+02:00", 6),  # Jan 1, 22:00 UTC
            point("2026-01-01T01:00:00Z", 2),
            point("2026-01-01T00:00:00Z", -1),
            point("2026-01-01T05:00:00Z", 1),
        ]
        wire = response(self.request, points, [point("2026-01-01T01:00:00Z", 50)])
        result = daily_rollup(self.request, wire)
        self.assertEqual(result["points"], 8)
        self.assertEqual(result["valid"], 6)
        days = result["days"][ITEM]
        self.assertEqual(set(days), {"2026-01-01", "2026-01-03"})
        self.assertEqual(days["2026-01-01"], {
            "hours": 6, "valid": 4, "open": "2", "high": "10", "low": "1", "close": "6",
            "sum": "19", "mean": "4.75"})
        self.assertEqual(days["2026-01-03"]["open"], "21")
        self.assertEqual(result["days"][OTHER]["2026-01-01"]["close"], "50")

    def test_empty_series_and_all_nonpositive_hours_remain_distinct(self):
        points = [point("2026-01-01T10:00:00Z", 0), point("2026-01-01T12:00:00Z", -2)]
        result = daily_rollup(self.request, response(self.request, points))
        self.assertEqual(result["days"][OTHER], {})
        self.assertEqual(result["days"][ITEM]["2026-01-01"], {
            "hours": 2, "valid": 0, "open": None, "high": None, "low": None, "close": None,
            "sum": "0", "mean": None})

    def test_exact_decimals_compressed_replay_and_correction(self):
        points = [point("2026-01-01T00:00:00Z", 1), point("2026-01-01T23:00:00Z", 2)]
        raw = response(self.request, points).replace(b'"price": 1', b'"price": 1.000000000000000004')
        wire = gzip.compress(raw)
        first = daily_rollup(self.request, wire)
        self.assertEqual(first, daily_rollup(self.request, wire))
        self.assertEqual(first["request_id"], request_id(self.request))
        self.assertEqual(first["wire_sha256"], hashlib.sha256(wire).hexdigest())
        day = first["days"][ITEM]["2026-01-01"]
        self.assertEqual(day["open"], "1.000000000000000004")
        self.assertEqual(day["sum"], "3.000000000000000004")
        self.assertEqual(day["mean"], "1.500000000000000002")
        corrected = daily_rollup(self.request, gzip.compress(response(self.request, points)))
        self.assertEqual(first["request_id"], corrected["request_id"])
        self.assertNotEqual(first["wire_sha256"], corrected["wire_sha256"])
        self.assertEqual(Decimal(corrected["days"][ITEM]["2026-01-01"]["mean"]), Decimal("1.5"))

    def test_reject_bad_timestamps_and_duplicate_utc_hours(self):
        for timestamp in ("2026-01-01T01:30:00Z", "2026-01-01T01:00:01Z",
                          "2026-01-01T02:00:00.000001Z", "2026-01-01T00:00:00",
                          "2026-01-04T00:00:00Z", "2026-01-01T01:00:00+01:00"):
            points = [point("2026-01-01T00:00:00Z", 1), point(timestamp, 2)]
            with self.subTest(timestamp=timestamp), self.assertRaises(ValueError):
                daily_rollup(self.request, response(self.request, points))

    def test_complete_30_day_window_and_wrong_interval_or_range(self):
        request = dict(self.request, to="2026-01-30")
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        points = [point((start + timedelta(hours=i)).isoformat(), i + 1) for i in range(720)]
        result = daily_rollup(request, response(request, points))
        self.assertEqual(result["points"], 720)
        days = result["days"][ITEM]
        self.assertEqual(len(days), 30)
        self.assertTrue(all(d["hours"] == d["valid"] == 24 for d in days.values()))
        self.assertEqual(days["2026-01-30"]["close"], "720")
        single = dict(request, to="2026-01-01")
        self.assertEqual(daily_rollup(single, response(single, points[:24]))["points"], 24)
        for change in ({"interval": "daily"}, {"interval": "10min"}, {"to": "2026-01-31"}):
            invalid = {**request, **change}
            with self.subTest(change=change), self.assertRaises(ValueError):
                daily_rollup(invalid, response(invalid, points[:1]))

    @patch("src.hourly_sample.load_catalog", return_value=[{"name": ITEM}, {"name": OTHER}])
    @patch("builtins.print")
    def test_only_daily_files_and_completed_replay_skips_transport(self, _print, _load):
        points = [point("2020-01-01T10:00:00Z", 15), point("2020-01-01T23:00:00Z", 19)]
        transport = Mock(side_effect=lambda request: response(request, points))
        with TemporaryDirectory() as folder:
            output = Path(folder)
            args = (Path("fixture.json"), date(2020, 1, 1), date(2020, 1, 2), output)
            first = sample(*args, count=2, transport=transport, sleep=Mock())
            self.assertEqual(transport.call_count, len(MARKETS))
            self.assertEqual({p.name for p in output.iterdir()}, {f"{m}.daily.json.gz" for m in MARKETS})
            for path in output.iterdir():
                data = json.loads(gzip.decompress(path.read_bytes()))
                self.assertEqual(data["days"][ITEM]["2020-01-01"]["mean"], "17")
                self.assertEqual(data["days"][OTHER], {})
                self.assertNotIn("2020-01-01T10:00:00Z", str(data))
                self.assertNotIn("rows", data)
                self.assertNotIn("wire", data)
            transport.reset_mock()
            self.assertEqual(sample(*args, count=2, transport=transport, sleep=Mock()), first)
            with self.assertRaises(ValueError):
                sample(*args, count=1, transport=transport, sleep=Mock())
            transport.assert_not_called()

    @patch("src.hourly_sample.load_catalog", return_value=[{"name": ITEM}, {"name": OTHER}])
    def test_bounds_fail_before_fetch_and_transport_error_stops_immediately(self, load):
        today = datetime.now(timezone.utc).date()
        closed = today - timedelta(days=1)
        transport = Mock(side_effect=TimeoutError)
        with TemporaryDirectory() as folder:
            output = Path(folder)
            for count, last in ((0, closed), (501, closed), (True, closed), (2, today)):
                with self.assertRaises(ValueError):
                    sample(Path("fixture.json"), last, last, output, count=count,
                           transport=transport, sleep=Mock())
            load.assert_not_called()
            transport.assert_not_called()
            with self.assertRaises(TimeoutError):
                sample(Path("fixture.json"), date(2020, 1, 1), date(2020, 1, 2), output,
                       count=2, transport=transport, sleep=Mock())
            transport.assert_called_once()
            self.assertEqual(list(output.iterdir()), [])
