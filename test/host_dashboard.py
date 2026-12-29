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

            def guest(session):
                with patch("dashboard.project_ai.ProjectAI._settings") as credentials, \
                     patch("dashboard.project_ai.ProjectAI._request") as model, \
                     patch("dashboard.research.model_route") as bedrock:
                    session.run()
                    assert not session.exception and len(session.metric) == 12 and session.dataframe
                    assert session.metric[-1].label in ("7 日波动率", "7-day volatility")
                    assert session.text_input and session.checkbox[0].disabled
                    assert not session.checkbox[0].value
                    next(b for b in session.button if b.label in ("查询并查看依据", "Retrieve evidence")).click().run()
                    assert not session.exception and not session.warning
                    assert any("SQL" in m.value for m in session.markdown)
                    credentials.assert_not_called()
                    model.assert_not_called()
                    bedrock.assert_not_called()

            a, b = browser(), browser()
            guest(a)
            guest(b)
            assert not a.code and not b.code
            assert a.title[0].value == "CS2 跨市场价格查询"
            a.radio(key="ui_language").set_value("English").run()
            assert a.title[0].value == "The market, in perspective."
            assert not a.exception and len(a.metric) == 12
            assert not a.checkbox[0].value and a.checkbox[0].disabled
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
            with patch("dashboard.project_ai.ProjectAI.available", return_value=True), \
                 patch("dashboard.project_ai.ProjectAI._request") as transport:
                a.button(key="request_ai").click().run()
                b.button(key="request_ai").click().run()
                first = a.session_state["access_request"]
                assert first != b.session_state["access_request"]
                assert a.checkbox[0].disabled and len(a.code) == 1
                access.approve(first, 1, folder)
                a.button(key="check_ai").click().run()
                assert not a.checkbox[0].disabled and not a.checkbox[0].value
                guest(b)
                a.checkbox[0].check().run()
                access.revoke(first, folder)
                next(btn for btn in a.button if btn.label == "Retrieve evidence").click().run()
                assert a.checkbox[0].disabled and not a.checkbox[0].value
                assert a.selectbox(key="item_variant").value == chosen
                guest(a)
                access.approve(b.session_state["access_request"], 1, folder)
                b.run()
                assert not b.checkbox[0].disabled
                b.button(key="end_ai").click().run()
                guest(b)
                transport.assert_not_called()
            print("PASS anonymous bilingual queries, AI opt-in, isolated approval, revoke and logout")


if __name__ == "__main__":
    check()
