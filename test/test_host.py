"""Verify the deployable release contract without installing host packages locally."""

import ast
import json
from pathlib import Path
import re
import unittest

from infra.build_host import host


ROOT = Path(__file__).resolve().parents[1]


class HostTests(unittest.TestCase):
    def setUp(self):
        self.template = host()
        self.resources = self.template["Resources"]
        self.data = self.resources["Launch"]["Properties"]["LaunchTemplateData"]

    def test_generated_template_is_current_and_pinned(self):
        saved = json.loads((ROOT / "infra/cs2-host.json").read_text(encoding="utf-8"))
        self.assertEqual(saved, self.template)
        self.assertEqual(saved["Parameters"]["HostType"]["Default"], "t4g.large")
        self.assertEqual(saved["Parameters"]["Model"]["Default"], "")
        self.assertEqual(saved["Parameters"]["ScheduleState"]["Default"], "DISABLED")
        parts = self.data["UserData"]["Fn::Base64"]["Fn::Join"][1]
        script = "".join(part if isinstance(part, str) else part["Ref"] for part in parts)
        self.assertLess(len(script.encode()), 16 * 1024)
        self.assertIn("tar.gz/Release", script)
        self.assertIn("ReleaseSHA256", script)
        self.assertLess(script.index("sha256sum --check"), script.index("tar -xzf"))
        self.assertNotIn("git pull", script)

    def test_host_is_private_and_cannot_modify_bronze(self):
        self.assertNotIn("SecurityGroupIngress", self.resources["PrivateGroup"]["Properties"])
        self.assertEqual(self.data["MetadataOptions"]["HttpTokens"], "required")
        self.assertTrue(self.data["BlockDeviceMappings"][0]["Ebs"]["Encrypted"])
        role = self.resources["HostRole"]["Properties"]
        grants = role["Policies"][0]["PolicyDocument"]["Statement"]
        self.assertEqual([g["Action"] for g in grants if str(g["Action"]).startswith("s3:")],
                         ["s3:ListBucket", "s3:GetObject"])
        self.assertEqual(grants[0]["Condition"]["StringEquals"]["s3:prefix"], "openskin/prices/")
        self.assertIn("/openskin/prices/*", grants[1]["Resource"]["Fn::Sub"])
        self.assertNotIn("iam:", json.dumps(grants))
        self.assertEqual(self.resources["ExplainDocs"]["Condition"], "UseModel")

    def test_schedules_only_target_stack_host(self):
        self.assertNotIn("InstanceId", self.template["Parameters"])
        self.assertNotIn("FirstLocalDay", self.template["Parameters"])
        self.assertEqual(self.resources["InstanceId"]["Type"], "AWS::EC2::Instance")
        for name in ("StartHost", "StopHost"):
            schedule = self.resources[name]["Properties"]
            self.assertNotIn("StartDate", schedule)
            self.assertEqual(schedule["EndDate"]["Fn::Sub"], "${AfterLastLocalDay}T07:00:00.000Z")
            self.assertIn("${InstanceId}", schedule["Target"]["Input"]["Fn::Sub"])

    def test_dashboard_unit_and_post_build_gate(self):
        unit = (ROOT / "infra/host/cs2-dashboard.service").read_text()
        path = re.search(r"streamlit run /opt/cs2/app/(\S+)", unit).group(1)
        self.assertTrue((ROOT / path).is_file())
        self.assertIn("--server.address 127.0.0.1", unit)
        etl = (ROOT / "infra/host/run-etl.sh").read_text()
        self.assertLess(etl.index("dbt build"), etl.index("SET tested_at"))
        self.assertIn("tested_at IS NULL", (ROOT / "dashboard/sql_tools.py").read_text(encoding="utf-8"))

    def test_backfill_params_are_not_shell_templates(self):
        source = (ROOT / "dags/cs2_pipeline.py").read_text()
        operators = [n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Call)
                     and getattr(n.func, "id", None) == "BashOperator"]
        self.assertEqual(len(operators), 2)
        for op in operators:
            command = next(k.value for k in op.keywords if k.arg == "bash_command")
            self.assertNotIn("{{", ast.unparse(command))
        self.assertIn('--start "$START_UTC" --end "$END_UTC"', source)
