"""Host-only read path and Streamlit interaction checks, without model calls."""
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from dashboard.mcp_server import VERSION
from dashboard.research import answer
from dashboard.sql_tools import ReadOnlyTools
from dashboard.trends import daily_trends


ITEM = "AK-47 | Redline (Field-Tested)"
ROOT = Path(__file__).resolve().parents[1]


def check_mcp():
    def request(key, method, **params):
        message = {"jsonrpc": "2.0", "method": method, "params": params}
        if key is not None:
            message["id"] = key
        return json.dumps(message) + "\n"

    calls = [("latest_prices", dict(item=ITEM)), ("compare_markets", dict(item=ITEM)),
             ("daily_trends", dict(item=ITEM, source="candles", market="buff", days=30)),
             ("daily_trends", dict(item=ITEM, source="provider", market="buff", days=30)),
             ("daily_trends", dict(item=ITEM, source="observed", market="steam", days=7)),
             ("rankings", dict(kind="gainers", limit=3))]
    wire = request(1, "initialize", protocolVersion=VERSION, capabilities={},
                   clientInfo={"name": "cs2-check", "version": "1"})
    wire += request(None, "notifications/initialized") + request(2, "ping") + request(3, "tools/list")
    wire += "".join(request(i, "tools/call", name=name, arguments=args)
                    for i, (name, args) in enumerate(calls, start=4))
    completed = subprocess.run([sys.executable, "-B", "-m", "dashboard.mcp_server"],
                               input=wire, text=True, capture_output=True, timeout=45, cwd=ROOT, check=True)
    responses = [json.loads(line) for line in completed.stdout.splitlines()]
    assert [m["id"] for m in responses] == list(range(1, len(wire.splitlines())))
    assert len(responses[2]["result"]["tools"]) == 4
    results = []
    for message in responses[3:]:
        result = message["result"]
        assert not result["isError"]
        results.append(json.loads(result["content"][0]["text"])["data"])
    latest, spread, candles, provider, observed, ranking = results
    assert len(candles) == 30 and any(p["close"] and p["valid"] for p in candles)
    assert len(latest) == 5 and all(r["market_hash_name"] == ITEM for r in latest)
    assert spread is None or spread["market_count"] >= 2
    assert len(provider) == 30 and any(p["price"] for p in provider)
    assert len(observed) == 7 and any(p["valid_sample_count"] for p in observed)
    assert len(ranking) == 3
    print("PASS private MCP subprocess, four tools, three daily sources", flush=True)


def check_queries():
    tools = ReadOnlyTools()
    today = datetime.now(timezone.utc).date()
    for source in ("observed", "provider"):
        raw = (tools.trend_observations(ITEM, 365, today) if source == "observed"
               else tools.provider_daily(ITEM))
        points = daily_trends(raw, source, 365, as_of=today)
        assert len(points) == (365 if source == "observed" else 30) * 5
        assert all(p["price_date"] < today for p in points)
        assert any(p["price"] is not None for p in points)
        if source == "provider":
            assert any(p["volatility_7d_pct"] is not None for p in points)
        print("PASS", source, "points", len(points), "valid", sum(p["price"] is not None for p in points),
              "end", max(p["price_date"] for p in points), flush=True)
    for question, name in (("7 日波动率", "price_trends"), ("采集均价趋势", "observed_trends"),
                           ("跨市场价差", "market_spread")):
        response = answer(question, ITEM, 7, tools, lang="zh")
        assert response["tool"] == name and response["rows"] and response["docs"]
    print("PASS all three research tools with SQL and local citations", flush=True)


def check_interactions():
    app = AppTest.from_file(str(ROOT / "dashboard/app.py"), default_timeout=40).run()
    assert not app.exception and not app.warning
    assert len(app.tabs) == 6
    assert app.selectbox(key="trend_source").value == "candles"
    assert app.radio(key="candle_mode").value == "ohlc"
    assert any("收盘减原生（USD）" in frame.value.columns for frame in app.dataframe)
    app.radio(key="candle_mode").set_value("line").run()
    assert not app.exception and not app.warning
    app.selectbox(key="trend_source").select("observed").run()
    app.selectbox(key="trend_days_observed").select(365).run()
    assert not app.exception and not app.warning
    app.selectbox(key="trend_source").select("provider").run()
    app.radio(key="rank_kind").set_value("gainers").run()
    app.selectbox(key="rank_days").select(7)
    app.selectbox(key="rank_limit").select(10)
    app.text_input(key="rank_search").set_value("AK-47")
    next(b for b in app.button if b.label == "查询排行").click().run()
    assert not app.exception and not app.warning
    table = next(frame.value for frame in app.dataframe if "排名" in frame.value.columns)
    assert len(table) == 10
    chosen = table["商品原名"].iloc[1]
    assert "AK-47" in chosen
    app.selectbox(key="rank_pick").select(1).run()
    assert not app.exception and app.selectbox(key="item_variant").value == chosen
    app.text_input(key="watch_threshold").set_value("0.00000001")
    app.button(key="watch_add").click().run()
    assert not app.exception and not app.warning
    assert len(app.session_state["_price_watch"].rules) == 1
    app.button(key="watch_check").click().run()
    assert not app.warning and not app.exception
    assert not app.session_state["_price_watch"].events
    app.button(key="watch_remove_0").click().run()
    assert not app.session_state["_price_watch"].rules
    app.radio(key="ui_language").set_value("English").run()
    assert not app.exception and not app.warning and app.checkbox(key="use_project_ai").disabled
    assert app.selectbox(key="item_variant").value == chosen
    print("PASS V2 chart, filters, rank selection, alert lifecycle, language and guest controls", flush=True)


if __name__ == "__main__":
    with patch("dashboard.project_ai.ProjectAI._request") as api, patch("dashboard.research.model_route") as model:
        check_queries()
        check_mcp()
        check_interactions()
        api.assert_not_called()
        model.assert_not_called()
