"""Private host acceptance for annual overlays and the two re-fitted forecasts."""
from datetime import datetime, timezone
from time import perf_counter
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from dashboard.forecast import HORIZONS, compare_windows
from dashboard.market_analysis import panel
from dashboard.sql_tools import ReadOnlyTools
from dashboard.year_history import DAY, FIRST, LAST, extend_pair, frozen_pair
from test.host_analytics import ITEM, ROOT


def check_data():
    t = ReadOnlyTools()
    today = datetime.now(timezone.utc).date()
    start = perf_counter()
    slices = t.annual_history(ITEM)
    print("ARCHIVE", len(slices), "slices in", round(perf_counter()-start, 3), flush=True)
    monthly = t.daily_pair(ITEM)
    fixed = panel(ITEM, *frozen_pair(ITEM, slices), today)
    old = panel(ITEM, *monthly, today)
    updates = t.annual_updates(ITEM, monthly[0][0])
    fresh = panel(ITEM, *extend_pair(ITEM, slices, *monthly, updates), today)
    assert len(fixed) == len(fresh) == 5
    for market, points in fresh.items():
        frozen = fixed[market]
        assert len(frozen) == 365 and frozen[0]["price_date"] == FIRST and frozen[-1]["price_date"] == LAST
        assert len(points) == 365 and points[-1]["price_date"] == today - DAY
        for before, after in zip(old[market], points[-30:]):
            for key in ("price_date", "close", "valid", "volume", "volume_request_id"):
                assert before[key] == after[key]
            if before["close"] is not None:
                assert before["request_id"] == after["request_id"]
        assert all(p["request_id"] and p["wire_sha256"] for p in points if p["close"] is not None)
        print("COVERAGE", market, len(points), sum(p["close"] is not None for p in points),
              points[0]["price_date"], points[-1]["price_date"], flush=True)
    for market in ("buff", "steam"):
        for horizon in HORIZONS:
            start = perf_counter()
            trial = compare_windows(fresh[market], horizon, today)
            s, c, long = trial["short"]["scores"], trial["common_scores"], trial["long"]
            matches = trial["common"]
            assert long["scores"] and len(long["pairs"]) > 30
            if s:
                assert c["count"] == s["count"] and c["baseline_rmse"] == s["baseline_rmse"]
                assert [p["target"] for p in matches] == [p["target"] for p in trial["short"]["pairs"]]
            print("RETRAIN", market, horizon, long["current"]["train_count"], "tests", len(long["pairs"]),
                  "paired", len(matches), "MAE old/new",
                  round(s["model_mae"], 4) if s else None, round(c["model_mae"], 4) if c else None,
                  "elapsed", round(perf_counter()-start,3), flush=True)


def check_ui():
    app = AppTest.from_file(str(ROOT / "dashboard/app.py"), default_timeout=40).run()
    def clean():
        assert not app.exception and not app.warning
        assert app.checkbox(key="use_project_ai").disabled

    clean()
    assert not any(widget.key == "v3_market" for widget in app.selectbox)
    app.text_input(key="item_search").set_value(ITEM).run()
    app.session_state["workspace_tab"] = "K 线与趋势"
    app.run()
    app.selectbox(key="trend_days_candles").select(365).run()
    clean()
    def dates(column):
        frame = next(df.value for df in app.dataframe if column in df.value.columns)
        assert len(frame) == 365
        return str(frame.iloc[-1]["统计日期（UTC）"])[:10], str(frame.iloc[0]["统计日期（UTC）"])[:10]

    print("LATEST", dates("收盘减原生（USD）"), flush=True)
    app.selectbox(key="trend_days_candles").select("archive").run()
    clean()
    assert dates("收盘减原生（USD）") == (str(FIRST), str(LAST))
    app.selectbox(key="trend_source").select("provider").run()
    app.selectbox(key="trend_days_provider").select(365).run()
    clean()
    assert dates("有效日价（USD）")[1] == str(datetime.now(timezone.utc).date()-DAY)
    app.session_state["workspace_tab"] = "预测与分析"
    app.run()
    app.selectbox(key="v3_market").select("buff").run()
    assert any("MAE 降幅" in table.value.columns for table in app.dataframe)
    app.radio(key="v3_replay").set_value(7).run()
    clean()
    assert any(len(table.value)>30 and "目标日" in table.value.columns for table in app.dataframe)
    app.radio(key="ui_language").set_value("English").run()
    clean()
    assert any("MAE reduction" in table.value.columns for table in app.dataframe)
    print("PASS frozen and rolling dates, 365 candles and native prices, matched errors, both languages")


def check_checkpoint_read():
    """Simulate retirement of yesterday's bar using already committed checkpoints."""
    t = ReadOnlyTools()
    live = t.daily_pair(ITEM)
    end = live[0][0]["last_day"]
    if end <= LAST:
        return
    start = end + DAY
    simulated = dict(live[0][0], first_day=start, last_day=start+29*DAY)
    snapshots = t.annual_updates(ITEM, simulated)
    assert snapshots
    history = t.annual_history(ITEM)
    empty = [[dict(r, first_day=start, last_day=start+29*DAY, samples={}, lineage={})
              for r in side] for side in live]
    restored = extend_pair(ITEM, history, *empty, snapshots)
    for old, new in zip(live, restored):
        for row, after in zip(old, new):
            assert row["market_code"] == after["market_code"]
            for d, sample in row["samples"].items():
                assert after["samples"][d] == sample
                assert after["lineage"][d][:2] == row["lineage"][d][:2]
    print("PASS retained corrections and sources", len(snapshots), flush=True)


if __name__ == "__main__":
    with patch("dashboard.project_ai.ProjectAI._request") as model:
        check_data()
        check_checkpoint_read()
        check_ui()
        model.assert_not_called()
