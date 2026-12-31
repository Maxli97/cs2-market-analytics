"""Run on the private host under the dashboard reader before installing V4."""
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir
from time import monotonic
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from dashboard.risk_links import examples, item_tags
from dashboard.favorite_prices import scan_favorites
from dashboard.favorites import list_rules, save_rule
from src import risk_journal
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
        assert doc["journal"] == "ok"
        check_favorites(tools, doc)
        check_ui()


def check_favorites(tools, doc):
    # Only the isolated directory supports mutations in the acceptance suite.
    assert risk.ROOT.parent == Path(gettempdir()) and risk.ROOT.name.startswith("tmp")
    names = [r["market_hash_name"] for r in tools._query(
        "SELECT market_hash_name FROM core.dim_item WHERE market_hash_name LIKE 'AK-47 | %%'"
        " ORDER BY market_hash_name LIMIT 100")]
    start = monotonic()
    pairs = scan_favorites(tools, names, datetime.now(timezone.utc))
    assert len(pairs) == 1000 and not any(r["status"] == "error" for r in pairs)
    totals = [sum(r["window"] == w and r["status"] == "ok" for r in pairs) for w in ("6h", "24h")]
    assert all(totals)
    print("PASS watchlist SQL", totals, "of 500 per window", round(monotonic()-start, 3), "seconds", flush=True)
    # Use a second temporary store so no real preference or UI fixture is altered.
    candidate = next((r for r in pairs if r["status"] == "ok" and abs(r["change_pct"]) >= 1), None)
    if candidate:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            save_rule(root, candidate["item"], window=candidate["window"], threshold=1)
            now = datetime.now(timezone.utc)
            for _ in range(2):
                assert risk_journal.publish(root, tools, doc, now, risk.phase) == "ok"
            count, entries = risk_journal.history(root, now.date(), "watch")
            assert 1 <= count <= 2 and len({r["direction"] for r in entries}) == count
            assert any(r["market"] == candidate["market"] for e in entries for r in e["rows"])
            print("PASS real alert and same-batch replay", count, "direction groups", flush=True)
    script = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"

    def browser():
        return AppTest.from_file(str(script), default_timeout=45).run()

    with patch("dashboard.favorite_ui.private", return_value=True), \
            patch("dashboard.project_ai.ProjectAI._request") as model, patch("dashboard.research.model_route") as route:
        app = browser()
        name = app.selectbox(key="item_variant").value
        app.button(key="add_favorite").click().run()
        assert not app.exception and app.radio(key="risk_view").value == "favorites"
        rule, = list_rules(risk.ROOT)
        assert rule["item"] == name and rule["threshold"] == 10
        prefix = "fav_" + rule["revision"]
        app.selectbox(key=prefix + "_window").select("6h")
        app.selectbox(key=prefix + "_direction").select("up")
        app.number_input(key=prefix + "_threshold").set_value(5)
        app.number_input(key=prefix + "_cooldown").set_value(12)
        next(b for b in app.button if b.label == "保存提醒").click().run()
        changed, = list_rules(risk.ROOT)
        assert [changed[k] for k in ("window","direction","threshold","cooldown")] == ["6h","up",5,12]
        assert risk_journal.publish(risk.ROOT, tools, doc, datetime.now(timezone.utc), risk.phase) == "ok"
        checked, current = risk_journal.latest(risk.ROOT)
        assert len(current[name]["rows"]) == 5 and current[name]["revision"] == changed["revision"]
        app = browser()
        app.button(key="manage_favorite").click().run()
        assert app.selectbox(key="favorite_item").value == name
        app.button(key="fav_preview").click().run()
        assert any("期末卖价 USD" in table.value for table in app.dataframe)
        app.checkbox(key="fav_" + changed["revision"] + "_enabled").uncheck()
        next(b for b in app.button if b.label == "保存提醒").click().run()
        paused, = list_rules(risk.ROOT)
        assert not paused["enabled"]
        app.radio(key="risk_view").set_value("digest").run()
        assert not app.exception and any(m.label == "自选提醒" for m in app.metric)
        app.radio(key="risk_view").set_value("history").run()
        assert not app.exception and app.selectbox(key="history_kind").value == "all"
        app.radio(key="ui_language").set_value("English").run()
        app.radio(key="risk_view").set_value("favorites").run()
        app.button(key="fav_" + paused["revision"] + "_remove").click().run()
        assert not app.exception and not list_rules(risk.ROOT)
        model.assert_not_called()
        route.assert_not_called()
    print("PASS add, edit, new session, comparisons, pause, digest, history and remove", flush=True)


def check_ui(script=None):
    script = script or Path(__file__).resolve().parents[1] / "dashboard" / "app.py"
    with patch("dashboard.project_ai.ProjectAI._request") as model, patch("dashboard.research.model_route") as route, \
            patch("dashboard.favorite_ui.private", return_value=True):
        app = AppTest.from_file(str(script), default_timeout=45).run()
        assert not app.exception
        initial = app.selectbox(key="item_variant").value
        app.button(key="risk_open").click().run()
        assert not app.exception and app.title[0].value == "市场风险预警中心"
        assert app.radio(key="risk_view").value == "digest" and any(m.label == "自选提醒" for m in app.metric)
        app.radio(key="risk_view").set_value("history").run()
        assert not app.exception and app.selectbox(key="history_kind").value == "all"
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
