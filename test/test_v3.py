"""Chronology, scoring, market integrity and missing-data boundaries."""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D
from unittest import TestCase
from unittest.mock import Mock

from dashboard.forecast import _ridge, forecast, score
from dashboard.insight_charts import anomaly_chart, backtest_chart
from dashboard.market_analysis import anomalies, liquidity, panel
from dashboard.screeners import screen
from dashboard.sql_tools import ReadOnlyTools
from test.test_candles import bar, provider, series, TODAY, DAY

NAME = "StatTrak™ AK-47 | Redline (Field-Tested)"


def series_fixture(prices, volumes=None):
    primary = [dict(series([bar(str(p)) if p is not None else None for p in prices]), market_hash_name=NAME)]
    native = []
    if volumes is not None:
        raw = dict(provider(["1234"] * len(prices)), revision=8, market_hash_name=NAME)
        for sample, value in zip(raw["samples"].values(), volumes):
            sample[1] = value
            sample[2] = 8765
        native.append(raw)
    return primary, native


def points(prices, volumes=None):
    sources = series_fixture(prices, volumes)
    return panel(NAME, *sources, TODAY)["steam"]


def quote(market, ask="11", bid="9", **custom):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return {**dict(market_hash_name=NAME, market_code=market, ask=D(ask), bid=D(bid),
                   bid_state="positive", ask_state="positive", usable_ask=D(ask), currency="USD",
                   freshness_status="fresh", batch_id="single", observed_at=now,
                   source_updated_at=now, checked_at=now, eligible_until=now,
                   present_in_latest_batch=True, trusted_receipt=True), **custom}


class ForecastTests(TestCase):
    def test_constant_series_has_no_error_and_expected_sample_counts(self):
        p = points([8] * 30)
        for h, count, train in ((1, 18, 26), (7, 6, 20)):
            report = forecast(p, h, TODAY)
            self.assertEqual(report["current"]["target"], TODAY + (h-1)*DAY)
            self.assertEqual(report["current"]["estimate"], 8)
            self.assertEqual(report["current"]["train_count"], train)
            self.assertEqual(len(report["pairs"]), count)
            self.assertEqual(report["pairs"][0]["train_count"], 8)
            self.assertEqual(report["scores"]["model_rmse"], 0)
            self.assertEqual(report["scores"]["baseline_mae"], 0)
            self.assertEqual(report["scores"]["direction_hits"], count)

    def test_no_future_targets_features_scaling_or_volume_in_each_forecast(self):
        p = points([10+i%6 for i in range(30)], list(range(30)))
        for h in (1, 7):
            history = forecast(p, h, TODAY)["pairs"]
            self.assertTrue(history)
            for old in history:
                edited = deepcopy(p)
                for r in edited:
                    if r["price_date"] > old["origin"]:
                        r.update(close=D("90000"), volume=None)
                actual = next(r for r in forecast(edited, h, TODAY)["pairs"] if r["origin"] == old["origin"])
                self.assertEqual(actual["estimate"], old["estimate"])
                self.assertEqual(actual["train_count"], old["train_count"])
                self.assertTrue(actual["uses_volume"])
                self.assertNotEqual(actual["actual"], old["actual"])
                self.assertEqual((actual["target"] - actual["origin"]).days, h)

    def test_regularized_solver_matches_closed_form(self):
        self.assertAlmostEqual(_ridge([(1,), (1,)], [0.2, 0.2], (1,)), 0.1)
        self.assertAlmostEqual(_ridge([(-1,), (1,)], [-0.2, 0.2], (1,)), 0.1)
        self.assertAlmostEqual(_ridge([(-1,), (1,)], [-0.2, 0.2], (8,)), 0.2)
        # Identical nonconstant columns remain well-defined under regularization.
        self.assertAlmostEqual(_ridge([(-1, -1), (1, 1)], [-0.3, 0.3], (1, 1)), 0.2)

    def test_no_replacement_for_stale_missing_or_insufficient_data(self):
        for h in (1, 7):
            p = points([1] * 30)
            for bad in (0, 2, True, 7.0):
                with self.assertRaises(ValueError):
                    forecast(p, bad, TODAY)
            with self.assertRaises(ValueError):
                forecast(p, h, TODAY - DAY)
            stale = forecast(p, h, TODAY + DAY)
            self.assertIsNone(stale["current"]["estimate"])
            self.assertEqual(stale["current"]["reason"], "stale")
            self.assertTrue(stale["pairs"])
            for pos in range(26, 30):
                copy = deepcopy(p)
                copy[pos].update(close=None, valid=0)
                self.assertEqual(forecast(copy, h, TODAY)["current"]["reason"], "gap")
            short = forecast(p[-9:], h, TODAY)
            self.assertEqual(short["current"]["reason"], "training")
            self.assertIsNone(short["scores"])
        self.assertEqual(forecast(p[-26:], 7, TODAY)["current"]["reason"], "evaluation")

    def test_wrong_origin_series_rejected(self):
        for key, value in (("market_hash_name", "other"), ("source", "provider"),
                           ("market_code", "buff"), ("revision", 99), ("price_date", date.min),
                           ("valid", 25), ("volume", False), ("close", D("-1"))):
            p = points([8] * 30)
            p[4][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                forecast(p, 1, TODAY)

    def test_metrics_same_pairs_with_ties(self):
        rows = [dict(origin_close=D(10), estimate=D(9), actual=D(8)),
                dict(origin_close=D(12), estimate=D(9), actual=D(12))]
        s = score(rows)
        self.assertEqual(s["model_mae"], D(2))
        self.assertEqual(s["baseline_mae"], D(1))
        self.assertEqual(s["model_rmse"], D(5).sqrt())
        self.assertEqual(s["baseline_rmse"], D(2).sqrt())
        self.assertEqual(s["direction_hits"], 1)
        self.assertIsNone(score([]))

    def test_native_price_is_not_a_predictor_and_volume_requires_complete_origin_rows(self):
        p = points([10] * 30, [2] * 30)
        self.assertEqual(p[0]["close"], D(10))
        self.assertTrue(forecast(p, 7, TODAY)["current"]["uses_volume"])
        p[-1]["volume"] = None
        self.assertFalse(forecast(p, 7, TODAY)["current"]["uses_volume"])
        self.assertEqual(forecast(p, 1, TODAY)["current"]["estimate"], 10)


class MarketTests(TestCase):
    def test_activity_missing_zero_and_rolling_volume_are_distinct(self):
        p = points([9] * 30, [None] * 23 + [0, 10, None, 20, 7, 0, 3])
        result = liquidity(NAME, [quote("steam")], {"steam": p})
        self.assertEqual(len(result), 5)
        row = result[0]
        self.assertEqual(row["reported_days"], 6)
        self.assertEqual(row["active_days"], 4)
        self.assertEqual(row["volume"], 40)
        self.assertEqual(row["volume_mean"], D(40)/6)
        self.assertIsNone(result[1]["volume"])
        self.assertEqual(row["spread"], D(2))
        self.assertEqual(row["relative_pct"], D(20))

    def test_missing_stale_unsupported_and_crossed_prices(self):
        rows = [quote("steam", bid="13"), quote("buff", freshness_status="stale_source"),
                quote("skinport"), quote("csfloat", bid="0"), quote("youpin", bid="11")]
        by_name = {r["market_code"]:r for r in liquidity(NAME, rows, {})}
        for m, reason in (("steam", "crossed"), ("buff", "stale_source"),
                          ("skinport", "unsupported_bid"), ("csfloat", "missing_bid")):
            self.assertEqual(by_name[m]["reason"], reason)
            self.assertIsNone(by_name[m]["relative_pct"])
        self.assertEqual(by_name["youpin"]["spread"], 0)
        self.assertIsNone(by_name["buff"]["ask"])
        with self.assertRaises(ValueError):
            liquidity(NAME, [quote("steam"), quote("buff", batch_id="different")], {})
        with self.assertRaises(ValueError):
            liquidity(NAME, [quote("steam", market_hash_name="other")], {})

    def test_correlation_requires_ten_actual_pairs_and_variance(self):
        p = points([10+i for i in range(30)], list(range(30)))
        row = liquidity(NAME, [], {"steam": p})[0]
        self.assertEqual(row["paired_days"], 29)
        self.assertLess(row["association"], 0)
        self.assertIsNone(liquidity(NAME, [], {"steam": p[-9:]})[0]["association"])
        for day in p:
            day["volume"] = 0
        self.assertIsNone(liquidity(NAME, [], {"steam": p})[0]["association"])

    def test_unverified_non_steam_volume_never_enters_models_or_ranks(self):
        c, n = series_fixture([8] * 30, [123456] * 30)
        c[0]["market_code"] = n[0]["market_code"] = "buff"
        history = panel(NAME, c, n, TODAY)["buff"]
        self.assertTrue(all(p["volume"] is None for p in history))
        self.assertFalse(forecast(history, 1, TODAY)["current"]["uses_volume"])
        for kind in ("volume", "volume7"):
            with self.assertRaises(ValueError):
                screen(Mock(), kind, "buff")

    def test_anomaly_requires_previous_window_and_ignores_future(self):
        p = points([100] * 28 + [105, 200], [10] * 28 + [20, 10])
        out = anomalies(p)
        self.assertIsNone(out[10]["flag"])
        self.assertIs(out[11]["flag"], False)
        self.assertEqual(out[28]["reference_count"], 14)
        self.assertEqual(out[28]["mad_pp"], 0)
        self.assertTrue(out[28]["flag"])
        self.assertEqual(out[28]["threshold_pp"], D(5))
        self.assertEqual(out[28]["volume_ratio"], D(2))
        self.assertEqual(out[28], anomalies(p[:-1])[-1])
        p[-3]["volume"] = None
        self.assertIsNone(anomalies(p)[28]["volume_ratio"])
        p[-3].update(close=None, valid=0)
        self.assertIsNone(anomalies(p)[28]["flag"])

    def test_sparse_missing_is_neither_quiet_nor_flagged(self):
        p = points([100, None] * 15)
        self.assertTrue(all(r["flag"] is None for r in anomalies(p)))
        data, chart = anomaly_chart(anomalies(p), lambda zh,en: en)
        self.assertEqual(len(data), 15)
        self.assertEqual(len(set(r["segment"] for r in data)), 15)
        self.assertEqual(len(chart["encoding"]["x"]["scale"]["domain"]), 30)

    def test_paired_read_bound_and_mixed_publication_guard(self):
        tools = ReadOnlyTools()
        candles, native = series_fixture([8] * 30, [1] * 30)
        tools._query = Mock(return_value=[dict(candles[0], series_kind="candles"),
                                          dict(native[0], series_kind="native", daily_sha256=None)])
        c, n = tools.daily_pair(NAME)
        self.assertEqual((c,n), (candles,native))
        sql, args = tools._query.call_args.args
        self.assertNotIn(NAME, sql)
        self.assertIn("LIMIT 10", sql)
        self.assertEqual(args, (NAME, NAME))
        n[0]["revision"] += 1
        with self.assertRaises(ValueError):
            panel(NAME, c, n, TODAY)

    def test_screens_parameterize_one_market_and_bound_output(self):
        tools = Mock()
        tools._query.return_value = []
        for kind, bound in (("spreads",20), ("moves",50), ("volume",20), ("volume7",20)):
            screen(tools, kind, "steam")
            sql, params = tools._query.call_args.args
            self.assertEqual(params, ("steam",))
            self.assertTrue(sql.endswith(f"LIMIT {bound}"))
            self.assertNotIn("volume_24h", sql)
        for kind, market in (("spreads", "skinport"), ("sql","steam"), ("volume", "x' OR true")):
            with self.assertRaises(ValueError):
                screen(tools, kind, market)
        self.assertEqual(tools._query.call_count, 4)

    def test_backtest_graph_splits_across_missing_targets(self):
        p = points([5] * 30)
        p[18].update(close=None, valid=0)
        pairs = forecast(p, 1, TODAY)["pairs"]
        data, _ = backtest_chart(pairs, lambda zh,en: en)
        self.assertEqual(len(data), 3 * len(pairs))
        self.assertEqual(len(set(r["segment"] for r in data)), 2)
