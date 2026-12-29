"""Exercise failure routing without writing an AWS log event."""
import ast
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from infra.host.airflow_alert import report_final_failure


ROOT = Path(__file__).resolve().parents[1]


class AlertTests(unittest.TestCase):
    @patch("infra.host.airflow_alert.subprocess.run")
    def test_only_dag_identity_is_sent(self, run):
        with patch.dict(os.environ, CS2_HOST_LOG="/cs2/test"):
            for dag in ("cs2_hourly", "cs2_backfill", "cs2_provider_daily"):
                report_final_failure({"task_instance": SimpleNamespace(dag_id=dag),
                                      "exception": "private database details"})
                run.assert_called_once_with(
                    ["/usr/bin/python3", "/opt/cs2/app/infra/host/report.py",
                     "ETL-FAILED final_task_failure dag=" + dag],
                    timeout=30, check=True)
                run.reset_mock()
            with self.assertRaises(ValueError):
                report_final_failure({"task_instance": SimpleNamespace(dag_id="untrusted")})
        with patch.dict(os.environ, clear=True):
            report_final_failure({})
        run.assert_not_called()

    def test_all_operations_have_a_final_failure_callback(self):
        tasks = {}
        for name in ("cs2_pipeline", "provider_history"):
            tree = ast.parse((ROOT / "dags" / f"{name}.py").read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "BashOperator":
                    params = {arg.arg: arg.value for arg in node.keywords}
                    self.assertEqual(params["on_failure_callback"].id, "report_final_failure")
                    tasks[params["task_id"].value] = params["retries"].value
        self.assertEqual(tasks, {"reconcile_and_test": 1, "reconcile_saved_range": 1,
                                 "import_closed_dates": 0})

    def test_only_hourly_runs_require_current_data(self):
        script = (ROOT / "infra/host/run-etl.sh").read_text(encoding="utf-8")
        self.assertLess(script.index("SET tested_at"), script.index("check_publication.sql"))
        self.assertIn('if [[ ${CS2_AIRFLOW_JOB:-} == hourly ]]', script)
        self.assertIn("BEGIN READ ONLY", (ROOT / "warehouse/check_publication.sql").read_text())
