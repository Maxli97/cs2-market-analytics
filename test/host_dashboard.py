"""Host-only Streamlit checks. Approvals here exist only in a test directory."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from dashboard import access


def check():
    with TemporaryDirectory() as scratch:
        folder = Path(scratch)
        original = access.active
        with patch.object(access, "active", side_effect=lambda code: original(code, folder)):
            def browser():
                script = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"
                return AppTest.from_file(str(script), default_timeout=40)

            def denied(session):
                with patch("dashboard.sql_tools.ReadOnlyTools._query") as query, \
                     patch("dashboard.research.answer") as agent, \
                     patch("dashboard.project_ai.ProjectAI._request") as model:
                    session.run()
                    assert not session.exception and not session.metric and not session.dataframe
                    assert not session.text_input and len(session.code) == 1
                    query.assert_not_called()
                    agent.assert_not_called()
                    model.assert_not_called()

            a, b = browser(), browser()
            denied(a)
            denied(b)
            first = a.session_state["access_request"]
            assert first != b.session_state["access_request"]
            assert a.title[0].value == "私有工作区"
            a.radio(key="ui_language").set_value("English").run()
            assert a.title[0].value == "Private workspace"
            assert a.session_state["access_request"] == first and not a.metric
            access.approve(first, 1, folder)
            denied(b)
            a.run()
            assert not a.exception and len(a.metric) == 8
            assert not a.checkbox[0].value
            next(button for button in a.button if button.label == "Retrieve evidence").click().run()
            assert not a.exception and a.dataframe and not a.warning
            a.text_input(key="item_search").set_value("AK-47 | Redline").run()
            assert a.selectbox(key="item_variant").value.startswith("AK-47 | Redline")
            a.selectbox(key="history_days").select(31).run()
            a.text_input(key="research_question").set_value("Steam 报价时效").run()
            chosen = a.selectbox(key="item_variant").value
            a.radio(key="ui_language").set_value("简体中文").run()
            assert not a.exception and a.selectbox(key="history_days").value == 31
            assert a.selectbox(key="item_variant").value == chosen
            assert a.text_input(key="research_question").value == "Steam 报价时效"
            assert not a.checkbox[0].value
            a.text_input(key="item_search").set_value("AK-47 红线").run()
            assert not a.exception and not a.warning
            assert a.selectbox(key="item_variant").value.startswith("AK-47 | Redline")
            assert "红线" in a.subheader[0].value
            next(button for button in a.button if button.label == "查询并查看依据").click().run()
            assert not a.exception and not a.warning
            assert any("QUERY_GUIDE.zh.md" in e.label for e in a.expander)
            assert any("市场" in frame.value.columns for frame in a.dataframe)
            chosen = a.selectbox(key="item_variant").value
            a.radio(key="ui_language").set_value("English").run()
            assert not a.exception and a.selectbox(key="item_variant").value == chosen
            assert a.text_input(key="item_search").value == "AK-47 红线"
            assert any("Market" in frame.value.columns for frame in a.dataframe)
            access.revoke(first, folder)
            denied(a)
            access.approve(b.session_state["access_request"], 1, folder)
            b.run()
            assert not b.exception and len(b.metric) == 8
            next(button for button in b.button if button.label == "结束本次会话").click().run()
            denied(b)
            print("PASS bilingual search, variant, window, question, evidence, session isolation, revocation and logout")


if __name__ == "__main__":
    check()
