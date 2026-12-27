"""Offline checks for the pilot template. No AWS calls or credentials."""

import json
from pathlib import Path
import unittest


TEMPLATE = Path(__file__).resolve().parents[1] / "infra" / "ec2-hours.json"


class HostScheduleTests(unittest.TestCase):
    def setUp(self):
        template = json.loads(TEMPLATE.read_text(encoding="utf-8"))
        self.parameters = template["Parameters"]
        self.resources = template["Resources"]

    def test_disabled_by_default_with_shared_trial_dates(self):
        self.assertEqual(self.parameters["ScheduleState"]["Default"], "DISABLED")
        for key in ("InstanceId", "FirstLocalDay", "AfterLastLocalDay"):
            self.assertNotIn("Default", self.parameters[key])
        schedules = {name for name, resource in self.resources.items()
                     if resource["Type"] == "AWS::Scheduler::Schedule"}
        self.assertEqual(schedules, {"StartHost", "StopHost"})
        for name in schedules:
            props = self.resources[name]["Properties"]
            self.assertEqual(props["State"], {"Ref": "ScheduleState"})
            self.assertEqual(props["StartDate"], {"Fn::Sub": "${FirstLocalDay}T07:00:00.000Z"})
            self.assertEqual(props["EndDate"], {"Fn::Sub": "${AfterLastLocalDay}T07:00:00.000Z"})
            self.assertEqual(props["GroupName"], {"Ref": "HostHours"})

    def test_host_hours_and_targets(self):
        for name, hour, action in [("StartHost", 7, "startInstances"), ("StopHost", 19, "stopInstances")]:
            props = self.resources[name]["Properties"]
            self.assertEqual(props["ScheduleExpressionTimezone"], "Etc/GMT+7")
            self.assertEqual(props["ScheduleExpression"], f"cron(0 {hour} * * ? *)")
            self.assertEqual(props["FlexibleTimeWindow"], {"Mode": "OFF"})
            target = props["Target"]
            self.assertEqual(target["Arn"]["Fn::Sub"], "arn:${AWS::Partition}:scheduler:::aws-sdk:ec2:" + action)
            self.assertEqual(target["RoleArn"], {"Fn::GetAtt": ["ScheduleRole", "Arn"]})
            self.assertEqual(json.loads(target["Input"]["Fn::Sub"]), {"InstanceIds": ["${InstanceId}"]})
            self.assertLessEqual(target["RetryPolicy"]["MaximumEventAgeInSeconds"], 900)

    def test_role_can_only_start_and_stop_one_host(self):
        role = self.resources["ScheduleRole"]["Properties"]
        trust, = role["AssumeRolePolicyDocument"]["Statement"]
        self.assertEqual(trust["Principal"], {"Service": "scheduler.amazonaws.com"})
        self.assertEqual(trust["Condition"]["StringEquals"], {
            "aws:SourceAccount": {"Ref": "AWS::AccountId"},
            "aws:SourceArn": {"Fn::GetAtt": ["HostHours", "Arn"]},
        })
        policy, = role["Policies"]
        statement, = policy["PolicyDocument"]["Statement"]
        self.assertEqual(set(statement["Action"]), {"ec2:StartInstances", "ec2:StopInstances"})
        self.assertEqual(statement["Resource"]["Fn::Sub"],
                         "arn:${AWS::Partition}:ec2:${AWS::Region}:${AWS::AccountId}:instance/${InstanceId}")
