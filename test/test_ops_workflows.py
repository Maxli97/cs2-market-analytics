"""Offline checks for the isolated, read-only Airflow status worker."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch

from src import ops_workflows as workflows


NOW = datetime(2027, 1, 2, 23, 18, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)


def records():
    hourly, daily, *manual = workflows.DAGS
    return [
        dict(dag=hourly, state="success", execution_date=NOW.replace(minute=0)-HOUR,
             start_date=NOW.replace(minute=1), end_date=NOW.replace(minute=3)),
        dict(dag=daily, state="success", execution_date=NOW.replace(hour=15, minute=15)-DAY,
             start_date=NOW.replace(hour=15, minute=15), end_date=NOW.replace(hour=16)),
        *(dict(dag=name, state=None, execution_date=None, start_date=None, end_date=None)
          for name in manual)
    ]


class WorkflowTests(TestCase):
    def test_single_local_read_and_explicit_role_gate(self):
        driver, db = MagicMock(), MagicMock()
        driver.connect.return_value.__enter__.return_value = db
        db.execute.return_value.fetchone.return_value = {"restricted": True}
        db.execute.return_value.fetchall.return_value = records()
        with patch.dict("sys.modules", {"psycopg": driver, "psycopg.rows": SimpleNamespace(dict_row=object())}):
            doc = workflows.collect(NOW)
            self.assertEqual(doc["status"], "ok")
            self.assertEqual(len(doc["rows"]), 5)
            self.assertEqual(doc["rows"][0]["duration_s"], 120)
            self.assertEqual(doc["rows"][3]["state"], "never")
            self.assertEqual(doc, json.loads(json.dumps(doc)))
            kwargs = driver.connect.call_args.kwargs
            self.assertEqual((kwargs["host"], kwargs["user"], kwargs["dbname"]),
                             ("/var/run/postgresql", "cs2_loader", "airflow"))
            self.assertNotIn("password", kwargs)
            self.assertIn("default_transaction_read_only=on", kwargs["options"])
            self.assertIn("statement_timeout=5000", kwargs["options"])
            self.assertIn("current_setting('transaction_read_only')='on'", db.execute.call_args_list[0].args[0])
            sql, args = db.execute.call_args.args
            self.assertEqual(args, (list(workflows.DAGS),))
            self.assertIn("LIMIT 1", sql)
            self.assertTrue(sql.endswith("LIMIT 5"))
            self.assertNotIn("conf", sql)
            db.reset_mock()
            db.execute.return_value.fetchone.return_value = {"restricted": False}
            self.assertEqual(workflows.collect(NOW)["reason"], "gate")
            self.assertEqual(db.execute.call_count, 1)

    def test_late_boundary_obeys_utc_grace_and_scheduled_host(self):
        run = records()
        run[0]["execution_date"] -= HOUR
        with patch.object(workflows, "_read", return_value=run):
            self.assertEqual(workflows.collect(NOW.replace(minute=14))["status"], "ok")
            self.assertTrue(workflows.collect(NOW.replace(minute=15))["rows"][0]["late"])
            self.assertFalse(workflows.collect(NOW.replace(hour=14, minute=7))["rows"][0]["late"])
        run = records()
        run[1]["execution_date"] -= DAY
        with patch.object(workflows, "_read", return_value=run):
            self.assertFalse(workflows.collect(NOW.replace(hour=15, minute=29))["rows"][1]["late"])
            self.assertTrue(workflows.collect(NOW.replace(hour=15, minute=30))["rows"][1]["late"])

    def test_warning_and_pending(self):
        run = records()
        run[0].update(state="running", end_date=None)
        with patch.object(workflows, "_read", return_value=run):
            result = workflows.collect(NOW)
            self.assertEqual(result["status"], "pending")
            self.assertIsNone(result["rows"][0]["duration_s"])
            run[1]["state"] = "failed"
            self.assertEqual(workflows.collect(NOW)["status"], "warning")
            run[1]["state"] = "sensitive"
            self.assertNotIn("sensitive", str(workflows.collect(NOW)))
            run[1].update(state="success", end_date=NOW-DAY)
            self.assertEqual(workflows.collect(NOW)["rows"][1]["state"], "unknown")

    def test_unexpected_response_and_errors(self):
        with patch.object(workflows, "_read", return_value=records()[:-1]):
            self.assertEqual(workflows.collect(NOW)["reason"], "invalid")
        for exc, reason in [(TimeoutError("private"), "timeout"), (RuntimeError("private"), "query")]:
            with patch.object(workflows, "_read", side_effect=exc):
                result = workflows.collect(NOW)
            self.assertEqual((result["reason"], result["rows"]), (reason, []))
            self.assertNotIn("private", str(result))
        with self.assertRaises(ValueError):
            workflows.collect(NOW.replace(tzinfo=None))

    def test_atomic_report_is_private_and_preserved_on_interruption(self):
        with TemporaryDirectory() as folder, patch.object(workflows, "_read", return_value=records()):
            path = Path(folder)
            doc = workflows.collect(NOW)
            workflows.publish(path, doc)
            report = path / "workflow.json"
            if os.name == "posix":
                self.assertEqual(report.stat().st_mode & 0o777, 0o640)
            with patch.object(workflows.os, "replace", side_effect=OSError):
                with self.assertRaises(OSError):
                    workflows.publish(path, {"status": "error"})
            self.assertEqual(list(path.iterdir()), [report])
            self.assertEqual(json.loads(report.read_bytes()), doc)

    def test_bilingual_render_and_unavailable(self):
        with patch.object(workflows, "_read", return_value=records()):
            doc = workflows.collect(NOW)
        for lang, label in (("zh", "状态"), ("en", "State")):
            st = Mock()
            t = lambda zh, en: zh if lang == "zh" else en
            workflows.render(st, doc, lang, t)
            self.assertIn(label, st.dataframe.call_args.args[0][0])
            workflows.render(st, None, lang, t)
            self.assertTrue(st.warning.called)
