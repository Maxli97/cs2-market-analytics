"""No API, EC2 or persistent writes in these checks."""
from datetime import datetime, timedelta, timezone
import gzip
import json
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch

from src.annual_history import (FIRST,LAST,DAY,HISTORY_END,MAX_ARCHIVE,MIN_FREE,MAX_ATTEMPTS,
                               MARKETS,windows,plan,signature,seconds_left,check_capacity,
                               get_body,reduce_response,counts,work)
from src.audit_annual import Coverage, dates
from src.openskin_raw import HTTPError
from src.openskin_history import request_id


class AnnualTests(TestCase):
    def test_every_market_and_day_exactly_once(self):
        expected = dates(FIRST, LAST)
        self.assertEqual(len(expected),365)
        for market in MARKETS:
            for kind in ("daily","hourly"):
                covered = dates(HISTORY_END+DAY, LAST)
                self.assertEqual(len(covered),30)
                for a,b in windows(market,kind):
                    self.assertTrue(a<=b)
                    chunk = dates(a,b)
                    self.assertFalse(covered & chunk)
                    covered.update(chunk)
                self.assertEqual(covered, expected)

    def test_plan_is_stable_paged_and_includes_tail(self):
        names = [f"variant {i}" for i in range(504)]
        self.assertEqual(signature(names),signature(names[::-1]))
        requests = list(plan(names))
        self.assertEqual(len(requests),44)
        self.assertEqual([len(x["items"]) for x in requests],[500]*22+[4]*22)
        self.assertEqual(set(requests[0]["items"])|set(requests[-1]["items"]), set(names))
        with self.assertRaises(ValueError):
            list(plan(["x","x"]))

    def test_daytime_cutoff_and_guards(self):
        def utc(day,hour,minute):
            return datetime(2026,12,day,hour,minute,tzinfo=timezone.utc)
        self.assertEqual(seconds_left(utc(30,15,15)),0)
        self.assertEqual(seconds_left(utc(30,17,0)),31200)
        self.assertEqual(seconds_left(utc(31,1,30)),600)
        self.assertEqual(seconds_left(utc(31,1,41)),0)
        self.assertEqual(seconds_left(utc(31,7,0)),0)
        check_capacity(0, MIN_FREE, 0, 2090, 0)
        for args in ((MAX_ARCHIVE,MIN_FREE,0,2090,1),(0,MIN_FREE-1,0,2090,0),
                     (0,MIN_FREE,1,2090,MAX_ATTEMPTS),(MAX_ARCHIVE//2,MIN_FREE,220,2090,0)):
            with self.assertRaises(RuntimeError):
                check_capacity(*args)

    def test_rate_limit_persists_and_stops(self):
        db = MagicMock()
        db.execute.return_value.fetchone.side_effect = [None,(1,)]
        transport = Mock(side_effect=HTTPError(429,"endpoint","600"))
        with self.assertRaises(HTTPError):
            get_body(db,1,{},transport,Mock())
        transport.assert_called_once()
        self.assertIn("provider.pause",db.execute.call_args.args[0])
        db.execute.return_value.fetchone.side_effect = [(1,)]
        with self.assertRaises(RuntimeError):
            get_body(db,1,{},transport,Mock())
        transport.assert_called_once()

    def test_no_new_fetch_in_shutdown_margin_but_finished_pages_can_be_checked(self):
        db = MagicMock(autocommit=True)
        req = next(plan(["a"]))
        db.execute.return_value.fetchone.side_effect = [(None,1,0),(None,1,1),(True,),(LAST,1,1)]
        cur = db.execute.return_value
        db.execute.side_effect = [cur, cur, cur, [(0,request_id(req))], cur, cur]
        with patch("src.annual_history.seconds_left", return_value=60), \
             patch("src.annual_history.get_body") as fetch, \
             patch("src.annual_history.initialize") as init, \
             patch("src.annual_history.archive_size", return_value=12), \
             patch("src.annual_history.shutil.disk_usage", return_value=Mock(free=MIN_FREE)), \
             patch("src.annual_history.plan", return_value=[req]), \
             patch("src.audit_annual.verify",return_value={"totals": {}}) as audit:
            self.assertFalse(work(db))
            init.assert_not_called()
            init.return_value = (1,["a"],1,"hash",None,1)
            with patch("builtins.print"):
                self.assertTrue(work(db))
            audit.assert_called_once_with(db,1)
            fetch.assert_not_called()
        self.assertTrue(work(db))

    def test_transient_525_is_bounded(self):
        db = MagicMock()
        db.execute.return_value.fetchone.side_effect = [None,(1,),None,(2,)]
        transport = Mock(side_effect=[HTTPError(525,"endpoint"),b"ok"])
        sleep=Mock()
        self.assertEqual(get_body(db,1,{},transport,sleep),b"ok")
        sleep.assert_called_once_with(8)

    def test_sparse_long_ranges_and_no_hourly_body(self):
        reqs = list(plan(["variant","empty"]))
        for req in reqs[:2]:
            entries=[dict(timestamp=req["to"]+"T00:00:00Z",price=11,volume=4),
                     dict(timestamp=req["from"]+"T00:00:00Z",price=10,volume=2)]
            if req["interval"]=="hourly":
                entries.append(dict(timestamp=req["from"]+"T23:00:00Z",price=0))
            wire = gzip.compress(json.dumps({**req,"count":2,"data":{"variant":entries,"empty":[]}}).encode())
            saved = reduce_response(req,wire)
            self.assertEqual(saved["empty"],{})
            self.assertNotIn("timestamp",json.dumps(saved))
            self.assertEqual(len(saved["variant"]),2)
            hours=3 if req["interval"]=="hourly" else 0
            self.assertEqual(counts(saved,req["interval"]),(2,2,hours))
            report = Coverage()
            report.add("variant",req["interval"],saved["variant"],dates(FIRST,LAST))
            self.assertEqual(report.result()["positive"],2)
            self.assertEqual(report.result()["hours"],hours)
            if hours:
                self.assertEqual(saved["variant"][req["from"]]["close"],"10")
                self.assertEqual(report.result()["one_hour_days"],2)
            else:
                self.assertEqual(saved["variant"][req["from"]],["10",2,None])

    def test_out_of_range_invalid_and_corrupt_day_rejected(self):
        for sample,kind in ((["NaN",1,None],"daily"),(["1",False,None],"daily"),
                            (dict(open="2",high="1",low="1",close="1",mean="1",sum="1",hours=1,valid=1),"hourly")):
            with self.assertRaises(ValueError):
                Coverage().add("a",kind,{"2026-01-01":sample},dates(FIRST,LAST))
        with self.assertRaises(ValueError):
            Coverage().add("a","daily",{"2026-12-30":["1",None,None]},dates(FIRST,LAST))
