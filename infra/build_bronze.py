"""Render a self-contained CloudFormation template for the hourly pilot."""

import ast
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def inline_source():
    """CloudFormation's Python ZipFile entry point is a single index.py."""
    nodes = []
    for module in ("openskin_raw", "openskin_bulk", "collect_openskin", "aws_collect"):
        tree = ast.parse((ROOT / "src" / (module + ".py")).read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("src."):
                continue
            if module == "collect_openskin" and isinstance(node, ast.FunctionDef) and node.name == "collect":
                break
            nodes.append(node)
    return ast.unparse(ast.Module(body=nodes, type_ignores=[])) + "\n"


def ref(name):
    return {"Ref": name}


def arn(name):
    return {"Fn::GetAtt": [name, "Arn"]}


def sub(value):
    return {"Fn::Sub": value}


def resource(kind, **properties):
    return {"Type": "AWS::" + kind, "Properties": properties}


def allow(actions, target):
    return {"Effect": "Allow", "Action": actions, "Resource": target}


def role(service, grants, conditions=None):
    trust = {"Effect": "Allow", "Principal": {"Service": service}, "Action": "sts:AssumeRole"}
    if conditions:
        trust["Condition"] = conditions
    return resource("IAM::Role",
                    AssumeRolePolicyDocument={"Version": "2012-10-17", "Statement": [trust]},
                    Policies=[{"PolicyName": "PilotResources", "PolicyDocument": {
                        "Version": "2012-10-17", "Statement": grants}}])


def bronze():
    objects = sub("${Bronze.Arn}/openskin/*")
    log_name = sub("/aws/lambda/${AWS::StackName}-hourly")
    r = {}
    r["Bronze"] = resource("S3::Bucket",
        BucketEncryption={"ServerSideEncryptionConfiguration": [
            {"ServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]},
        OwnershipControls={"Rules": [{"ObjectOwnership": "BucketOwnerEnforced"}]},
        VersioningConfiguration={"Status": "Enabled"},
        PublicAccessBlockConfiguration={"BlockPublicAcls": True, "BlockPublicPolicy": True,
                                        "IgnorePublicAcls": True, "RestrictPublicBuckets": True})
    r["Bronze"].update(DeletionPolicy="Retain", UpdateReplacePolicy="Retain")
    r["EnforceWrites"] = resource("S3::BucketPolicy", Bucket=ref("Bronze"), PolicyDocument={
        "Version": "2012-10-17", "Statement": [
            {"Effect": "Deny", "Principal": "*", "Action": "s3:*",
             "Resource": [arn("Bronze"), sub("${Bronze.Arn}/*")],
             "Condition": {"Bool": {"aws:SecureTransport": "false"}}},
            {"Effect": "Deny", "Principal": "*", "Action": "s3:PutObject", "Resource": objects,
             "Condition": {"Null": {"s3:if-none-match": "true"}}}]})
    r["HourlyLogs"] = resource("Logs::LogGroup", LogGroupName=log_name, RetentionInDays=14)
    r["WorkerRole"] = role("lambda.amazonaws.com", [
        allow("s3:ListBucket", arn("Bronze")),
        allow(["s3:PutObject", "s3:GetObject"], [
            sub("${Bronze.Arn}/openskin/prices/*"),
            sub("${Bronze.Arn}/openskin/control/rate-limited.json")]),
        allow(["logs:CreateLogStream", "logs:PutLogEvents"], arn("HourlyLogs"))])
    r["Collector"] = resource("Lambda::Function", FunctionName=sub("${AWS::StackName}-hourly"),
        Runtime="python3.12", Handler="index.handler", Role=arn("WorkerRole"),
        MemorySize=2048, Timeout=180, Environment={"Variables": {"BRONZE_BUCKET": ref("Bronze")}},
        Code={"ZipFile": inline_source()})
    r["NoRetry"] = resource("Lambda::EventInvokeConfig", FunctionName=ref("Collector"),
        Qualifier="$LATEST", MaximumRetryAttempts=0, MaximumEventAgeInSeconds=300)
    r["Clock"] = {"Type": "AWS::Scheduler::ScheduleGroup"}
    r["InvokeRole"] = role("scheduler.amazonaws.com", [allow("lambda:InvokeFunction", arn("Collector"))],
        {"StringEquals": {"aws:SourceAccount": ref("AWS::AccountId"), "aws:SourceArn": arn("Clock")}})
    r["Hourly"] = resource("Scheduler::Schedule", GroupName=ref("Clock"),
        State=ref("CollectionState"), ScheduleExpression="rate(1 hour)", EndDate=ref("EndUtc"),
        FlexibleTimeWindow={"Mode": "OFF"}, Target={
            "Arn": arn("Collector"), "RoleArn": arn("InvokeRole"),
            "Input": json.dumps({"time": "<aws.scheduler.scheduled-time>"}),
            "RetryPolicy": {"MaximumRetryAttempts": 0, "MaximumEventAgeInSeconds": 300}})
    r["Hourly"]["DependsOn"] = ["NoRetry", "EnforceWrites", "SuccessMetric"]
    r["Alerts"] = resource("SNS::Topic", DisplayName="CS2 V1",
        Subscription=[{"Protocol": "email", "Endpoint": ref("AlertEmail")}])
    r["AlertsPolicy"] = resource("SNS::TopicPolicy", Topics=[ref("Alerts")], PolicyDocument={
        "Version": "2012-10-17", "Statement": [{
            "Effect": "Allow", "Principal": {"Service": "cloudwatch.amazonaws.com"},
            "Action": "sns:Publish", "Resource": ref("Alerts"),
            "Condition": {"ArnLike": {"aws:SourceArn": sub(
                "arn:${AWS::Partition}:cloudwatch:${AWS::Region}:${AWS::AccountId}:alarm:${AWS::StackName}-*")}}}]})
    r["SuccessMetric"] = resource("Logs::MetricFilter", LogGroupName=ref("HourlyLogs"),
        FilterPattern="{ $.items > 0 }", MetricTransformations=[{
            "MetricNamespace": ref("AWS::StackName"), "MetricName": "Published", "MetricValue": "1"}])
    r["Failure"] = resource("CloudWatch::Alarm", AlarmName=sub("${AWS::StackName}-failure"),
        AlarmActions=[ref("Alerts")], Namespace="AWS/Lambda", MetricName="Errors",
        Dimensions=[{"Name": "FunctionName", "Value": ref("Collector")}],
        Period=300, Statistic="Sum", Threshold=1, ComparisonOperator="GreaterThanOrEqualToThreshold",
        EvaluationPeriods=1, TreatMissingData="notBreaching")
    r["Missing"] = resource("CloudWatch::Alarm", AlarmName=sub("${AWS::StackName}-missing"),
        AlarmActions=[ref("Alerts")], Namespace=ref("AWS::StackName"), MetricName="Published",
        Period=300, Statistic="Sum", Threshold=1, ComparisonOperator="LessThanThreshold",
        EvaluationPeriods=18, TreatMissingData="breaching")
    return {"AWSTemplateFormatVersion": "2010-09-09",
            "Description": "Private CS2 V1 Bronze, hourly collection and alarms.",
            "Parameters": {
                "AlertEmail": {"Type": "String", "NoEcho": True},
                "EndUtc": {"Type": "String", "Description": "UTC end of the approved pilot, ISO 8601"},
                "CollectionState": {"Type": "String", "Default": "DISABLED", "AllowedValues": ["DISABLED", "ENABLED"]}},
            "Resources": r,
            "Outputs": {"Bucket": {"Value": ref("Bronze")}, "Function": {"Value": ref("Collector")},
                        "AlertTopic": {"Value": ref("Alerts")}}}


def budget():
    notifications = []
    for kind, threshold in (("ACTUAL", 50), ("ACTUAL", 80), ("ACTUAL", 100), ("FORECASTED", 100)):
        notifications.append({"Notification": {"NotificationType": kind, "ComparisonOperator": "GREATER_THAN",
                              "Threshold": threshold, "ThresholdType": "PERCENTAGE"},
                              "Subscribers": [{"SubscriptionType": "EMAIL", "Address": ref("AlertEmail")}]})
    return {"AWSTemplateFormatVersion": "2010-09-09",
            "Description": "Monthly account-wide gross cost alerts. No automated budget actions.",
            "Parameters": {"AlertEmail": {"Type": "String", "NoEcho": True}},
            "Resources": {"AccountBudget": resource("Budgets::Budget", Budget={
                "BudgetName": "cs2-v1-monthly-gross", "BudgetLimit": {"Amount": 50, "Unit": "USD"},
                "TimeUnit": "MONTHLY", "BudgetType": "COST",
                "CostTypes": {"IncludeCredit": False, "IncludeRefund": False, "IncludeTax": False}},
                NotificationsWithSubscribers=notifications)}}


if __name__ == "__main__":
    for name, template in [("bronze", bronze()), ("budget", budget())]:
        (ROOT / "infra" / f"cs2-{name}.json").write_text(json.dumps(template, indent=2) + "\n", encoding="utf-8")
