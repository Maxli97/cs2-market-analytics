"""Check the scheduled import without starting a scheduler, subprocess or network call."""
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

from infra.host.airflow_alert import report_final_failure


class RollingDagTests(unittest.TestCase):
    def setUp(self):
        dag, timetable, task = MagicMock(), Mock(), Mock()
        modules = {
            "airflow": SimpleNamespace(DAG=dag),
            "airflow.operators.bash": SimpleNamespace(BashOperator=task),
            "airflow.timetables.interval": SimpleNamespace(CronDataIntervalTimetable=timetable),
        }
        with patch.dict(sys.modules, modules):
            runpy.run_path(str(Path(__file__).resolve().parents[1] / "dags" / "rolling_daily.py"))
        dag.assert_called_once()
        task.assert_called_once()
        self.assertEqual(dag.call_args.args, ("cs2_rolling_daily",))
        self.dag, self.task = dag.call_args.kwargs, task.call_args.kwargs
        timetable.assert_called_once_with("15 15 * * *", timezone="UTC")
        self.assertIs(self.dag["schedule"], timetable.return_value)

    def test_first_interval_ends_at_december_30_local_0815(self):
        self.assertIs(self.dag["catchup"], False)
        self.assertEqual(self.dag["max_active_runs"], 1)
        start = self.dag["start_date"]
        self.assertEqual(start, datetime(2026, 12, 29, 15, 15, tzinfo=timezone.utc))
        first_end = start + timedelta(days=1)
        self.assertEqual(first_end.astimezone(timezone(timedelta(hours=-7))).isoformat(),
                         "2026-12-30T08:15:00-07:00")
        self.assertEqual((first_end.date() - timedelta(days=1)).isoformat(), "2026-12-29")
        self.assertEqual(self.task["env"], {
            "TARGET_UTC": "{{ data_interval_end.in_timezone('UTC').subtract(days=1).to_date_string() }}"
        })

    def test_fixed_command_and_retry_policy(self):
        self.assertEqual(self.task["bash_command"], 'cd /opt/cs2/app && /opt/cs2/venv/bin/python '
                         '-B -m src.rolling_daily --target "$TARGET_UTC"')
        self.assertIs(self.task["append_env"], True)
        self.assertEqual(self.task["retries"], 1)
        self.assertEqual(self.task["retry_delay"], timedelta(minutes=10))
        self.assertEqual(self.task["execution_timeout"], timedelta(hours=3))
        self.assertNotIn("on_retry_callback", self.task)

    @patch("infra.host.airflow_alert.subprocess.run")
    def test_final_failure_sends_only_allowlisted_dag_id(self, run):
        callback = self.task["on_failure_callback"]
        self.assertIs(callback, report_final_failure)
        with patch.dict(os.environ, CS2_HOST_LOG="/cs2/test"):
            callback({"task_instance": SimpleNamespace(dag_id="cs2_rolling_daily"),
                      "exception": "private details"})
            with self.assertRaises(ValueError):
                callback({"task_instance": SimpleNamespace(dag_id="cs2_rolling_daily_other")})
        run.assert_called_once_with(
            ["/usr/bin/python3", "/opt/cs2/app/infra/host/report.py",
             "ETL-FAILED final_task_failure dag=cs2_rolling_daily"], check=True, timeout=30)
