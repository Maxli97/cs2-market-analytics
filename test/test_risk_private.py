"""Access checks and fault isolation for the shared loopback-only pilot."""
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from dashboard import favorite_ui
from src import risk_monitor as monitor
from test.test_risk_calendar import page, IEM
from test.test_risk_valve import channel, post, SALE


class PrivateAccess(TestCase):
    def test_private_loopback_only(self):
        for host in ("127.0.0.1:8501", "localhost", "[::1]:8501"):
            headers = {"Host": host}
            st = SimpleNamespace(context=SimpleNamespace(headers=headers))
            self.assertTrue(favorite_ui.private(st))
            for name in ("Forwarded", "X-Forwarded-For", "x-Real-IP", "X-Forwarded-Proto"):
                st.context.headers = {**headers, name: "example"}
                self.assertFalse(favorite_ui.private(st))
        for host in ("", "127.0.0.1.example.net", "localhost:80000/path", "my-server.ts.net"):
            self.assertFalse(favorite_ui.private(SimpleNamespace(context=SimpleNamespace(headers={"host": host}))))

    def test_blocked_session_does_not_touch_private_storage(self):
        st = Mock()
        st.context.headers = {"Host": "external.example"}
        t = lambda zh, en: en
        with patch.object(favorite_ui, "list_rules") as rules, patch.object(favorite_ui.journal, "digest") as digest:
            favorite_ui.shortcut(st, Mock(), "Example", t)
            favorite_ui.highlight(st, t, None, {})
            favorite_ui.render(st, Mock(), "favorites", "en", t, None)
            rules.assert_not_called()
            digest.assert_not_called()
            st.button.assert_not_called()

    def test_local_storage_failure_keeps_public_instrumentation(self):
        now = datetime(2026, 12, 26, tzinfo=timezone.utc)
        tools = Mock()
        tools._query.return_value = []

        def fetch(url):
            return page(IEM) if url in monitor.risk_calendar.URLS else channel(post(SALE))

        with TemporaryDirectory() as tmp, patch.object(monitor.risk_journal, "publish", side_effect=OSError("private")):
            doc = monitor.refresh(Path(tmp), tools, now, fetch)
            self.assertEqual(monitor.read(Path(tmp)), doc)
            self.assertEqual(doc["journal"], "unavailable")
            self.assertEqual(doc["calendar"]["status"], "ok")
            self.assertEqual(len(doc["prices"]["coverage"]), 10)
            self.assertNotIn("private", str(doc))
