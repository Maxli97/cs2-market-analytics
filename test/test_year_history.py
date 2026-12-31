"""Year archive isolation, overlapping publications and paired model comparisons."""
from copy import deepcopy
from decimal import Decimal
from unittest import TestCase
from unittest.mock import Mock

from dashboard.forecast import compare_windows, forecast, reduction
from dashboard.market_analysis import panel
from dashboard.sql_tools import ReadOnlyTools
from test.compare_year import Measures
from dashboard.year_history import LABEL, FIRST, LAST, DAY, archive_index, extend_pair, frozen_pair
from src.annual_history import windows
from src.openskin_bulk import MARKETS
from test.test_candles import bar


ITEM = "AK-47 | Redline (Field-Tested)"


def make_slice(market, kind, begin, end, receipt, price="10", dated=False):
    value = bar(price) if kind == "hourly" else [price, 0, 123]
    samples = {(begin+i*DAY).isoformat(): value for i in range((end-begin).days+1)}
    when = "2026-12-31T00:00:00+00:00"
    refs = {key: [receipt, "wire", when, "digest"] for key in samples} if dated else {}
    return dict(label=LABEL, market_hash_name=ITEM, market_code=market, kind=kind,
                first_day=begin, last_day=end, request_id=None if dated else receipt,
                wire_sha256="wire", daily_sha256="digest", received_at=when,
                lineage=refs, samples=samples)


def fixture():
    archive = []
    current = {"hourly": [], "daily": []}
    for market in MARKETS:
        for kind in current:
            for i, (start, end) in enumerate(windows(market, kind)):
                archive.append(make_slice(market, kind, start, end, f"block-{i}"))
            archive.append(make_slice(market, kind, LAST-29*DAY, LAST, "seed", "12", True))
            row = make_slice(market, kind, LAST-28*DAY, LAST+DAY, "new", "15", True)
            row.update(request_id="new", revision=1000006)
            current[kind].append(row)
    return archive, current["hourly"], current["daily"]


class YearHistoryTests(TestCase):
    def test_reader_binds_identity_and_archive_and_limits_rows(self):
        t = ReadOnlyTools()
        t._query = Mock(return_value=[])
        name = "x'; DROP VIEW marts.annual_daily; --"
        self.assertEqual(t.annual_history(name), [])
        sql, params = t._query.call_args.args
        self.assertNotIn(name, sql)
        self.assertEqual(params, (LABEL, name))
        self.assertIn("marts.annual_daily", sql)
        self.assertTrue(sql.endswith("LIMIT 33"))
        with self.assertRaises(ValueError):
            t.annual_history("")

    def test_frozen_and_corrected_tail_preserve_exact_daily_origin(self):
        archive, primary, native = fixture()
        frozen = frozen_pair(ITEM, list(reversed(archive)))
        old = panel(ITEM, *frozen, LAST+DAY)["steam"]
        self.assertEqual((len(old), old[0]["price_date"], old[-1]["price_date"]), (365, FIRST, LAST))
        self.assertEqual(old[-1]["request_id"], "seed")
        self.assertEqual(old[-1]["close"], 12)
        self.assertEqual(old[0]["request_id"], "block-0")
        self.assertEqual(old[0]["volume"], 0)
        combined = extend_pair(ITEM, archive, primary, native)
        markets = panel(ITEM, *combined, LAST+2*DAY)
        latest = markets["steam"]
        self.assertEqual(len(latest), 365)
        self.assertEqual(latest[0]["price_date"], FIRST+DAY)
        self.assertEqual(latest[-31]["request_id"], "seed")
        self.assertEqual(latest[-30]["request_id"], "new")
        self.assertEqual(latest[-2]["close"], 15)
        self.assertEqual(latest[-1]["price_date"], LAST+DAY)
        self.assertEqual(latest[-1]["ma30"], 15)
        self.assertTrue(all(r["volume"] is None for r in markets["buff"]))

    def test_missing_corrected_value_is_not_backfilled_by_an_older_copy(self):
        archive, c, n = fixture()
        c[0]["samples"].pop(LAST.isoformat())
        merged = extend_pair(ITEM, archive, c, n)
        data = panel(ITEM, *merged, LAST+2*DAY)["steam"]
        self.assertIsNone(data[-2]["close"])
        self.assertIsNone(data[-2]["request_id"])
        self.assertIsNone(data[-1]["change_1d_pct"])
        self.assertIsNone(data[-1]["ma30"])

    def test_unreported_volume_has_no_receipt_and_zero_volume_keeps_its_receipt(self):
        archive, c, n = fixture()
        n[0]["samples"].pop(LAST.isoformat())
        n[0]["lineage"].pop(LAST.isoformat())
        for sources in ((c, n), extend_pair(ITEM, archive, c, n)):
            data = panel(ITEM, *sources, LAST+2*DAY)["steam"]
            self.assertIsNone(data[-2]["volume_request_id"])
            self.assertIsNone(data[-2]["volume_received_at"])
            self.assertEqual(data[-1]["volume"], 0)
            self.assertEqual(data[-1]["volume_request_id"], "new")

    def test_missing_or_duplicated_request_fails_even_if_no_quotes(self):
        archive, c, n = fixture()
        self.assertEqual(len(archive), 32)
        archive[0]["samples"] = {}
        self.assertTrue(archive_index(ITEM, archive))
        for invalid in (archive[1:], archive + [archive[-1]], archive[1:] + [archive[1]],
                        [dict(archive[0], first_day=FIRST+DAY)] + archive[1:],
                        [dict(archive[0], market_hash_name="another")] + archive[1:]):
            with self.assertRaises(ValueError):
                extend_pair(ITEM, invalid, c, n)
        n[0]["revision"] += 1
        with self.assertRaises(ValueError):
            extend_pair(ITEM, archive, c, n)

    def test_damaged_dates_or_missing_receipts_fail_closed(self):
        archive, primary, native = fixture()
        lost = archive[3]
        lost["lineage"].pop(LAST.isoformat())
        with self.assertRaises(ValueError):
            frozen_pair(ITEM, archive)
        archive[0]["samples"]["2024-01-01"] = bar("9")
        with self.assertRaises(ValueError):
            extend_pair(ITEM, archive, primary, native)

    def test_equal_target_replay_and_scale_with_no_future_leakage(self):
        p = [dict(price_date=FIRST+i*DAY, valid=15, market_code="buff", revision=2, source="candles",
                  close=Decimal(50 + i%9), market_hash_name=ITEM, request_id=str(i))
             for i in range(365)]
        for h, count, recent_count in ((1,353,18), (7,341,6)):
            trial = compare_windows(p, h, LAST+DAY)
            self.assertEqual(trial["long"]["scores"]["count"], count)
            self.assertEqual(trial["common_scores"]["count"], recent_count)
            self.assertEqual(trial["short"], forecast(p[-30:], h, LAST+DAY))
            self.assertEqual(trial["common"], trial["long"]["pairs"][-recent_count:])
            limited = compare_windows(p, h, LAST+DAY, full_replay=False)
            self.assertEqual(limited["common"], trial["common"])
            self.assertEqual(limited["long"]["current"], trial["long"]["current"])
            self.assertEqual(limited["common_scores"]["baseline_mae"],
                             trial["short"]["scores"]["baseline_mae"])
            edited = deepcopy(p)
            edited[-1].update(close=Decimal("0.01"))
            model = compare_windows(edited, h, LAST+DAY, full_replay=False)
            self.assertEqual(model["common"][-1]["estimate"], trial["common"][-1]["estimate"])
            self.assertNotEqual(model["common"][-1]["actual"], trial["common"][-1]["actual"])

    def test_corrections_survive_the_30_day_boundary_without_filling_missing_dates(self):
        archive, _, _ = fixture()
        parts = archive_index(ITEM, archive)["steam","hourly"]
        from dashboard.year_history import merge_series
        recent = dict(make_slice("steam","hourly",LAST+3*DAY,LAST+32*DAY,"now","42"),
                      revision=1000037)
        corrected = dict(make_slice("steam","hourly",LAST-DAY,LAST+DAY,"recheck","27"),
                         revision=1000006)
        delayed = dict(make_slice("steam","hourly",LAST,LAST+2*DAY,"later","28"),
                       revision=1000007)
        delayed["samples"][LAST.isoformat()] = bar(None)
        merged = merge_series(parts, recent, [delayed, corrected])
        self.assertEqual(merged["first_day"], FIRST+32*DAY)
        self.assertEqual(merged["samples"][LAST.isoformat()]["close"], "27")
        self.assertEqual(merged["lineage"][LAST.isoformat()][0], "recheck")
        self.assertEqual(merged["samples"][(LAST+DAY).isoformat()]["close"], "28")
        self.assertEqual(merged["uncovered_days"], 0)
        self.assertEqual(merge_series(parts, recent, [corrected])["uncovered_days"], 1)
        with self.assertRaises(ValueError):
            merge_series(parts, recent, [dict(delayed,revision=1000040)])
        t = ReadOnlyTools()
        t._query = Mock(return_value=[])
        t.annual_updates(ITEM, dict(recent,first_day=LAST-DAY,last_day=LAST+28*DAY))
        t._query.assert_not_called()
        t.annual_updates(ITEM, recent)
        sql, args = t._query.call_args.args
        self.assertIn("marts.annual_updates",sql)
        self.assertTrue(sql.endswith("LIMIT 3650"))
        self.assertEqual(args,(ITEM,FIRST+32*DAY,LAST+32*DAY,LAST+3*DAY,1000037))

    def test_no_manufactured_percentage_and_unpaired_scores(self):
        self.assertEqual(reduction(Decimal("2"), Decimal("1.5")), Decimal("25"))
        self.assertEqual(reduction(Decimal("1"), Decimal("1.1")), Decimal("-10"))
        self.assertIsNone(reduction(Decimal(0), Decimal(0)))
        self.assertIsNone(reduction(Decimal(0), Decimal("3")))

    def test_error_tail_uses_same_pairs_without_altering_totals(self):
        from dashboard.forecast import score
        def make(estimate):
            return dict(actual=Decimal(10), estimate=Decimal(estimate),
                        origin_close=Decimal(9), uses_volume=False)
        short = [make(11), make(15), make(12)]
        long = [make(10), make(20), make(11)]
        aggregate = Measures()
        fitted = {"train_count":10, "estimate":Decimal(11)}
        aggregate.add({"short":dict(current=fitted, pairs=short, scores=score(short)),
                       "long":dict(current=fitted), "common":long, "common_scores":score(long)})
        result = aggregate.result()
        self.assertEqual(result["pairs"],3)
        self.assertEqual(result["mae_reduction"],-37.5)
        self.assertEqual(result["old_tail_error"],5)
        self.assertEqual(result["year_tail_error"],10)
        self.assertAlmostEqual(result["non_tail_reduction"],100*2/3)
