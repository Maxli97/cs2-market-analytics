from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from dashboard.access import active, approve, new_request, require_access, revoke
from dashboard.sql_tools import ReadOnlyTools


class AccessTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.now = 1_800_000_000
        clock = patch("dashboard.access.time.time", return_value=self.now)
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.code = new_request()

    def test_default_deny_and_unique_session(self):
        self.assertFalse(active(self.code, self.directory))
        approve(self.code, 1, self.directory)
        self.assertTrue(active(self.code, self.directory))
        self.assertFalse(active(new_request(), self.directory))
        revoke(self.code, self.directory)
        self.assertFalse(active(self.code, self.directory))

    def test_expiry_and_limits(self):
        for hours in [0, 13, True]:
            with self.assertRaises(ValueError):
                approve(self.code, hours, self.directory)
        approve(self.code, 1, self.directory)
        self.clock.return_value += 3599
        self.assertTrue(active(self.code, self.directory))
        self.clock.return_value += 1
        self.assertFalse(active(self.code, self.directory))
        with self.assertRaises(ValueError):
            approve(self.code, 2, self.directory)

    def test_bad_files_and_paths(self):
        for code in ("../access", "", None):
            with self.assertRaises(ValueError):
                approve(code, 1, self.directory)
            self.assertFalse(active(code, self.directory))
        for text in ('{"expires":123}', "bad", "null", "[]"):
            (self.directory / self.code).write_text(text)
            self.assertFalse(active(self.code, self.directory))
        approve(self.code, 1, self.directory)
        target = new_request()
        (self.directory / self.code).rename(self.directory / target)
        self.assertFalse(active(target, self.directory))

    def test_unapproved_stops_before_query(self):
        browser = Mock()
        browser.session_state = type("Session", (dict,), {})()
        browser.button.return_value = False
        browser.stop.side_effect = PermissionError()
        with patch("dashboard.access.active", return_value=False), self.assertRaises(PermissionError):
            require_access(browser)
        browser.stop.assert_called_once()

    def test_revoked_cannot_even_open_connection(self):
        connector = Mock()
        reader = ReadOnlyTools(connector, access_check=Mock(side_effect=PermissionError))
        for method in (reader.health, lambda: reader.latest_prices("A"),
                       lambda: reader.search_items("AK"), lambda: reader.provider_daily("B")):
            with self.assertRaises(PermissionError):
                method()
        connector.assert_not_called()
