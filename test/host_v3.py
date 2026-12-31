"""Read-only acceptance of the private forecast, activity and anomaly UI."""
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from dashboard.forecast import HORIZONS, forecast
from dashboard.market_analysis import anomalies, liquidity, panel
from dashboard.screeners import screen
from dashboard.sql_tools import ReadOnlyTools
from test.host_analytics import ITEM


def check_reader():
    tools = ReadOnlyTools()
    today = datetime.now(timezone.utc).date()
    candles, native = tools.daily_pair(ITEM)
    assert candles == tools.candle_daily(ITEM)
    assert native == tools.provider_daily(ITEM)
    markets = panel(ITEM, candles, native, today)
    assert len(markets) == 5 and all(len(p) == 30 for p in markets.values())
    spreads = liquidity(ITEM, tools.latest_prices(ITEM), markets)
    print("SOURCE", candles[0]["last_day"], "revision", candles[0]["revision"], flush=True)
    tested = {h: 0 for h in HORIZONS}
    for info in spreads:
        m = info["market_code"]
        points = markets[m]
        if info["reason"] == "paired":
            assert info["bid"] <= info["ask"]
            assert info["relative_pct"] == 100 * info["spread"] / ((info["ask"] + info["bid"])/2)
        moves = anomalies(points)
        print("MARKET", m, info["reason"], "reported", info["reported_days"], "matches",
              info["paired_days"], "flags", sum(r["flag"] is True for r in moves), flush=True)
        for h in HORIZONS:
            report = forecast(points, h, today)
            if not report["scores"]:
                continue
            score = report["scores"]
            assert 0 < score["count"] <= (18 if h == 1 else 6)
            prices = {p["price_date"]: p["close"] for p in points}
            for row in report["pairs"]:
                assert row["actual"] == prices[row["target"]]
                assert row["origin_close"] == prices[row["origin"]]
                assert (row["target"] - row["origin"]).days == h
            for key, label in (("estimate", "model"), ("origin_close", "baseline")):
                errors = [row[key] - prices[row["target"]] for row in report["pairs"]]
                assert sum(map(abs, errors))/len(errors) == score[label+"_mae"]
                assert (sum(e*e for e in errors)/len(errors)).sqrt() == score[label+"_rmse"]
            if report["current"]["estimate"] is not None:
                assert report["current"]["target"] >= today
                tested[h] += 1
            print("REPLAY", m, h, score["count"], "model/base MAE",
                  round(score["model_mae"], 4), round(score["baseline_mae"], 4), flush=True)
    assert all(tested.values()), "Expected a fresh active series for both horizons"
    print("PASS matched dates, USD scores, qualified forecasts", tested, flush=True)

    for kind, market in (("spreads", "csfloat"), ("volume", "steam"), ("volume7", "steam"),
                         ("moves", "buff"), ("moves", "steam")):
        start = perf_counter()
        rows = screen(tools, kind, market)
        elapsed = perf_counter()-start
        assert len(rows) <= (50 if kind == "moves" else 20)
        assert all(r["market_code"] == market for r in rows)
        if kind == "spreads":
            values = [row["relative_pct"] for row in rows]
            assert values == sorted(values)
            for row in rows:
                assert row["checked_at"] <= row["eligible_until"]
                assert 0 < row["bid"] <= row["ask"]
                ratio = 200 * (row["ask"] - row["bid"]) / (row["ask"] + row["bid"])
                assert abs(row["relative_pct"] - ratio) < Decimal("1e-10")
        if kind in ("volume", "volume7"):
            days = 7 if kind == "volume7" else 1
            units = [r["volume"] for r in rows]
            assert units == sorted(units, reverse=True)
            for row in rows[:2]:
                raw = next(r for r in tools.provider_daily(row["market_hash_name"]) if r["market_code"] == market)
                volumes = [v[1] for day, v in raw["samples"].items()
                           if 0 <= (row["last_day"] - datetime.fromisoformat(day).date()).days < days]
                assert len(volumes) == days and sum(volumes) == row["volume"]
        if kind == "moves":
            for row in rows[:2]:
                name = row["market_hash_name"]
                match = anomalies(panel(name, *tools.daily_pair(name), today)[market])[-1]
                assert match["flag"] and row["change_pct"] == match["change_pct"]
                assert row["reference_count"] >= 10
        print("PASS", kind, market, "rows", len(rows), "seconds", round(elapsed, 3), flush=True)


def check_ui():
    path = Path(__file__).resolve().parents[1] / "dashboard/app.py"
    app = AppTest.from_file(str(path), default_timeout=35).run()

    def healthy():
        assert not app.exception and not app.warning
        assert app.checkbox(key="use_project_ai").disabled

    healthy()
    app.text_input(key="item_search").set_value(ITEM).run()
    assert app.selectbox(key="item_variant").value == ITEM
    app.session_state["workspace_tab"] = "预测与分析"
    app.run()
    app.selectbox(key="v3_market").select("buff").run()
    healthy()
    assert len(app.radio(key="v3_replay").options) == 2
    app.radio(key="v3_replay").set_value(7).run()
    assert any("模型 RMSE" in table.value.columns for table in app.dataframe)
    app.radio(key="v3_view").set_value("moves").run()
    app.button(key="v3_screen_moves").click().run()
    healthy()
    app.radio(key="v3_view").set_value("liquidity").run()
    app.selectbox(key="v3_market").select("steam").run()
    app.radio(key="v3_criterion").set_value("volume7").run()
    app.button(key="v3_screen_volume7").click().run()
    healthy()
    app.radio(key="v3_criterion").set_value("volume").run()
    app.button(key="v3_screen_volume").click().run()
    healthy()
    if any(widget.key == "v3_pick" for widget in app.selectbox):
        name = next(frame.value for frame in app.dataframe if "当日成交量" in frame.value.columns and
                    "原名" in frame.value.columns)["原名"].iloc[0]
        app.selectbox(key="v3_pick").select(0).run()
        assert app.selectbox(key="item_variant").value == name
    app.radio(key="ui_language").set_value("English").run()
    app.radio(key="v3_view").set_value("liquidity").run()
    app.selectbox(key="v3_market").select("csfloat").run()
    app.radio(key="v3_criterion").set_value("spreads").run()
    app.button(key="v3_screen_spreads").click().run()
    healthy()
    assert any("Spread / midpoint" in table.value.columns for table in app.dataframe)
    print("PASS bilingual horizons, comparison, markers, activity and guest state", flush=True)


if __name__ == "__main__":
    with patch("dashboard.project_ai.ProjectAI._request") as api, patch("dashboard.research.model_route") as bedrock:
        check_reader()
        check_ui()
        api.assert_not_called()
        bedrock.assert_not_called()
