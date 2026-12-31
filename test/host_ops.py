"""Acceptance on the existing private host. Never touches production preferences."""
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from dashboard import ops_cost
from src import ops_monitor as ops


def check_data(full=False):
    doc = ops.read(ops.ROOT / "health.json")
    sample = doc["samples"][-1]
    print("HEALTH", sample, flush=True)
    assert sample["db_bytes"] and sample["history_bytes"] and sample["free"] > 20 * ops.GIB
    assert doc["scheduler"] == "active" and doc["risk_timer"] == "active"
    assert doc["journal"] == "ok" and doc["risk_checked"]
    now = datetime.now(timezone.utc)
    assert 0 <= (now - datetime.fromisoformat(sample["checked"])).total_seconds() < 5400
    for key, n in (("hourly",24), ("quotes",5), ("daily",10)):
        part = doc["quality"][key]
        print(key, part["status"], len(part["rows"]), part["duration_ms"], "ms", part.get("reason",""), flush=True)
        if part["status"] == "error":
            from dashboard import ops_quality
            from dashboard.sql_tools import ReadOnlyTools
            getattr(ops_quality, "_" + key)(ReadOnlyTools(), now)
        assert len(part["rows"]) == n and part["status"] != "error"
    workflow = ops.read(ops.RECOVERY / "workflow.json")
    print("WORKFLOW", [(r["dag"],r["state"]) for r in workflow["rows"]], flush=True)
    assert len(workflow["rows"]) == 5 and workflow["status"] != "error"
    assert ops_cost.read(ops.ROOT)
    state = ops.read(ops.ROOT / "private-status.json")
    print("PRIVATE", state["state"], state.get("files"), state.get("bytes"), state.get("error"), flush=True)
    assert state["state"] == "ok" and state["billing"] and state["sqlite"]
    if full:
        db = ops.read(ops.RECOVERY / "backup.json")
        assert db["state"] == "ok" and db["drill"]["sha256"] == db["backup"]["sha256"]
        assert db["drill"]["tables"] == len(db["backup"]["tables"])
        print("RESTORED", db["drill"]["tables"], db["drill"]["rows"], db["drill"]["elapsed"], flush=True)
    print("PASS telemetry, private restore and billing access", flush=True)


def check_ui():
    script = Path.cwd() / "dashboard" / "app.py"
    with patch("dashboard.project_ai.ProjectAI._request") as model, patch("dashboard.research.model_route") as route:
        with patch("dashboard.favorite_ui.private", return_value=False):
            guest = AppTest.from_file(str(script), default_timeout=40).run()
            assert not guest.exception and all(b.key != "ops_open" for b in guest.button)
        with patch("dashboard.favorite_ui.private", return_value=True):
            app = AppTest.from_file(str(script), default_timeout=45).run()
            name = app.selectbox(key="item_variant").value
            app.button(key="ops_open").click().run()
            assert not app.exception and app.title[0].value == "运行与费用" and len(app.dataframe) >= 4
            app.radio(key="ops_page").set_value("recovery").run()
            assert not app.exception and any(h.value == "备份与恢复" for h in app.subheader)
            app.radio(key="ops_page").set_value("cost").run()
            assert not app.exception and app.selectbox(key="ops_bill_month").value
            app.radio(key="ui_language").set_value("English").run()
            assert not app.exception and app.title[0].value == "Operations and costs"
            app.radio(key="ops_page").set_value("quality").run()
            assert not app.exception and app.dataframe
            app.button(key="ops_back").click().run()
            assert not app.exception and app.selectbox(key="item_variant").value == name
        model.assert_not_called()
        route.assert_not_called()
    print("PASS private bilingual operations, guest exclusion and return to item", flush=True)


if __name__ == "__main__":
    import sys
    check_data("--full" in sys.argv)
    check_ui()
