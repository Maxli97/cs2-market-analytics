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
            access.approve(first, 1, folder)
            denied(b)
            a.run()
            assert not a.exception and len(a.metric) == 8
            assert not a.checkbox[0].value
            next(button for button in a.button if button.label == "Retrieve evidence").click().run()
            assert not a.exception and a.dataframe and not a.warning
            access.revoke(first, folder)
            denied(a)
            access.approve(b.session_state["access_request"], 1, folder)
            b.run()
            assert not b.exception and len(b.metric) == 8
            next(button for button in b.button if button.label == "End this session").click().run()
            denied(b)
            print("PASS private sessions, SQL and agent denial, approval, isolation, revocation and logout")


if __name__ == "__main__":
    check()
