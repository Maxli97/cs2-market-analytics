from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from dashboard import ops_ui
from src import ops_monitor as monitor


NOW = datetime(2027, 1, 3, 16, 25, tzinfo=timezone.utc)


def sample(at):
    return {"checked": at.isoformat(), "free": 123}


class OperationsMonitorTests(TestCase):
    def test_hourly_replay_and_month_rollover(self):
        old = [sample(NOW-timedelta(hours=h)) for h in range(801)]
        rows = monitor.series(old, dict(sample(NOW), free=321))
        self.assertEqual(len(rows), 744)
        self.assertEqual(rows[-1]["free"], 321)
        self.assertGreater(rows[0]["checked"], (NOW-timedelta(days=31)).isoformat())
        self.assertEqual(monitor.series([], sample(NOW)), [sample(NOW)])

    def test_stale_and_future(self):
        self.assertTrue(ops_ui._fresh(NOW.isoformat(), NOW, 90))
        for bad in (None, "", "invalid", NOW.replace(tzinfo=None).isoformat(),
                    (NOW-timedelta(minutes=90)).isoformat(), (NOW+timedelta(minutes=1)).isoformat()):
            self.assertFalse(ops_ui._fresh(bad, NOW, 90))

    def test_db_failure_never_emits_a_false_zero_or_exposes_private_rows(self):
        with TemporaryDirectory() as tmp, patch.object(monitor,"collect",return_value={
                "checked":NOW.isoformat(), "hourly":{"tested":21}, "quotes":{"eligible":13}}), \
                patch.object(monitor,"_service",return_value="active"):
            root = Path(tmp) / "ops"
            risk = Path(tmp) / "risk"
            risk.mkdir()
            (risk / "latest.json").write_text(json.dumps({"journal":"ok","prices":{"secret":1}}))
            tools = Mock()
            tools._query.side_effect = RuntimeError("secret")
            doc = monitor.refresh(root, risk, tools, NOW)
            self.assertNotIn("secret", str(doc))
            self.assertIsNone(doc["samples"][-1]["db_bytes"])
            self.assertEqual(doc["samples"][-1]["eligible"], 13)
            self.assertEqual(monitor.read(root/"health.json"), doc)
            self.assertEqual(monitor.read(root/"absent.json"), {})
            self.assertIn("LIMIT 1", tools._query.call_args.args[0])

    def test_private_view_rechecks_access(self):
        st = Mock()
        st.context = SimpleNamespace(headers={"Host":"public.invalid"})
        st.stop.side_effect = PermissionError()
        with self.assertRaises(PermissionError), patch.object(monitor, "read") as read:
            ops_ui.render(st,"en",lambda zh,en: en)
        read.assert_not_called()

    def test_host_service_boundaries(self):
        folder = Path("infra/host")
        for name in ("backup", "ops", "workflows"):
            unit = (folder / f"cs2-{name}.service").read_text()
            self.assertIn("PrivateNetwork=true", unit)
            self.assertIn("NoNewPrivileges=true", unit)
            self.assertNotIn("EnvironmentFile=", unit)
            self.assertIn("CPUQuota=", unit)
        for name in ("backup","ops"):
            timer = (folder / f"cs2-{name}.timer").read_text()
            self.assertIn("Persistent=false",timer)
            self.assertIn("WakeSystem=false",timer)
        self.assertIn("User=cs2_dashboard", (folder/"cs2-ops.service").read_text())
        self.assertIn("User=cs2_loader", (folder/"cs2-backup.service").read_text())
