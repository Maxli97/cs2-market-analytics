"""Run on the private host under the dashboard reader before installing V4."""
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from dashboard.risk_links import examples, item_tags
from dashboard.risk_prices import _asks, _closes
from dashboard.sql_tools import ReadOnlyTools
from src import risk_monitor as risk


def check():
    tools = ReadOnlyTools()
    with TemporaryDirectory() as tmp, patch.object(risk, "ROOT", Path(tmp)):
        now = datetime.now(timezone.utc)
        start = monotonic()
        doc = risk.refresh(Path(tmp), tools, now)
        assert risk.read() == doc
        for source in ("news", "calendar"):
            feed = doc[source]
            print(source, feed["status"], len(feed["events"]), flush=True)
            assert feed["status"] == "ok" and feed["receipts"]
        coverage = doc["prices"]["coverage"]
        print("CHECK", round(monotonic() - start, 2), "seconds", len(doc["prices"]["alerts"]), "flags", flush=True)
        for row in coverage:
            print(*(row[k] for k in ("window", "market", "status", "checked", "flagged")), flush=True)
        assert len(coverage) == 10
        for row in coverage:
            if row["status"] == "error":
                fun = _asks if row["window"] == "6h" else _closes
                fun(tools, row["market"], now)
                raise AssertionError("Transient failure. Recheck coverage.")
        assert all(any(r["window"] == w and r["status"] == "ok" for r in coverage)
                   for w in ("6h", "1d"))
        assert doc["prices"]["linked"]
        for category in ("sticker", "knife", "glove", "skin", "covert", "case", "capsule", "terminal",
                         "patch", "charm", "souvenir"):
            total, names = examples(tools, {"tags": [category]})
            print(category, total, flush=True)
            assert total > 0 and all(category in tags for tags in item_tags(tools, names).values())
        name = "Sticker | FURIA | Singapore 2026"
        assert "sticker" in item_tags(tools, [name])[name]
        wraps = "★ Hand Wraps | Leather (Field-Tested)"
        assert item_tags(tools, [wraps])[wraps] == ["glove"]
        assert examples(tools, {"tags": ["sticker"], "scope": "Singapore 2026"})[0] > 0
        for row in doc["prices"]["alerts"]:
            assert abs((float(row["current"]) / float(row["previous"]) - 1) * 100 - row["change_pct"]) < 1e-7
        print("PASS V4 sources, market checks, cohort samples and percentage reconciliation", flush=True)
        check_ui()


def check_ui(script=None):
    script = script or Path(__file__).resolve().parents[1] / "dashboard" / "app.py"
    with patch("dashboard.project_ai.ProjectAI._request") as model, patch("dashboard.research.model_route") as route:
        app = AppTest.from_file(str(script), default_timeout=45).run()
        assert not app.exception
        initial = app.selectbox(key="item_variant").value
        app.button(key="risk_open").click().run()
        assert not app.exception and app.title[0].value == "市场风险预警中心"
        app.radio(key="risk_view").set_value("calendar").run()
        assert not app.exception and app.dataframe and app.selectbox(key="risk_fixture").value
        app.radio(key="ui_language").set_value("English").run()
        assert not app.exception and app.title[0].value == "Market risk center"
        app.radio(key="risk_view").set_value("moves").run()
        assert not app.exception and app.dataframe
        app.radio(key="risk_window").set_value("1d").run()
        assert not app.exception
        app.button(key="risk_back").click().run()
        assert not app.exception and app.selectbox(key="item_variant").value == initial
        app.button(key="risk_open").click().run()
        app.radio(key="risk_view").set_value("calendar").run()
        name = app.selectbox(key="risk_sample").value
        app.button(key="risk_detail_" + name).click().run()
        assert not app.exception and app.selectbox(key="item_variant").value == name
        model.assert_not_called()
        route.assert_not_called()
        print("PASS V4 bilingual views, window filter, back and exact-item drilldown", flush=True)


if __name__ == "__main__":
    check()
