"""Render a private analytics host and its bounded start/stop schedules."""

import json
import re

from infra.build_bronze import ROOT, allow, arn, ref, resource, role, sub


def bootstrap():
    script = (ROOT / "infra/host/bootstrap.sh").read_text(encoding="utf-8")
    names = {"Region": ref("AWS::Region"), "Model": ref("Model")}
    parts = re.split(r"@([a-zA-Z0-9]+)@", script)
    for index in range(1, len(parts), 2):
        key = parts[index]
        parts[index] = names.get(key, ref(key))
    return {"Fn::Base64": {"Fn::Join": ["", parts]}}


def host():
    doc = json.loads((ROOT / "infra/ec2-hours.json").read_text(encoding="utf-8"))
    doc["Description"] = "CS2 private analytics, verified release, 07:00 to 19:00 UTC-07."
    p, r = doc["Parameters"], doc["Resources"]
    del p["InstanceId"]
    # A new host launches immediately. Its first stop must be active even
    # when deployment happens after local midnight or after the 07:00 start.
    del p["FirstLocalDay"]
    for key in ("StartHost", "StopHost"):
        del r[key]["Properties"]["StartDate"]
    p.update({
        "BronzeBucket": {"Type": "String", "AllowedPattern": "cs2-v1-[a-z0-9-]+-bronze-[a-z0-9]+"},
        "Release": {"Type": "String", "AllowedPattern": "[0-9a-f]{40}"},
        "ReleaseSHA256": {"Type": "String", "AllowedPattern": "[0-9a-f]{64}"},
        "Model": {"Type": "String", "AllowedValues": ["", "us.amazon.nova-2-lite-v1:0"], "Default": ""},
        "HostType": {"Type": "String", "Default": "t4g.large", "AllowedValues": ["t4g.large", "m7i-flex.large"]},
        "AlertTopic": {"Type": "String", "AllowedPattern": "arn:aws:sns:us-east-1:[0-9]{12}:cs2-v1-ingest-Alerts-[A-Za-z0-9]+"},
    })
    doc["Conditions"] = {"ARM": {"Fn::Equals": [ref("HostType"), "t4g.large"]},
                         "UseModel": {"Fn::Equals": [ref("Model"), "us.amazon.nova-2-lite-v1:0"]}}
    r["HostLogs"] = resource("Logs::LogGroup", LogGroupName=sub("/cs2/${AWS::StackName}/host"), RetentionInDays=14)
    r["HostStream"] = resource("Logs::LogStream", LogGroupName=ref("HostLogs"), LogStreamName="analytics")
    r["HostRole"] = role("ec2.amazonaws.com", [
        {**allow("s3:ListBucket", sub("arn:${AWS::Partition}:s3:::${BronzeBucket}")),
         "Condition": {"StringEquals": {"s3:prefix": "openskin/prices/"}}},
        allow("s3:GetObject", sub("arn:${AWS::Partition}:s3:::${BronzeBucket}/openskin/prices/*")),
        allow("logs:PutLogEvents", arn("HostLogs")),
        allow(["ssm:UpdateInstanceInformation", "ssmmessages:CreateControlChannel",
               "ssmmessages:CreateDataChannel", "ssmmessages:OpenControlChannel",
               "ssmmessages:OpenDataChannel"], "*")])
    r["ExplainDocs"] = resource("IAM::Policy", PolicyName="ExplainProjectDocs", Roles=[ref("HostRole")],
        PolicyDocument={"Version": "2012-10-17", "Statement": [allow("bedrock:InvokeModel", [
            sub("arn:aws:bedrock:${AWS::Region}:${AWS::AccountId}:inference-profile/us.amazon.nova-2-lite-v1:0"),
            *[f"arn:aws:bedrock:{region}::foundation-model/amazon.nova-2-lite-v1:0"
              for region in ("us-east-1", "us-east-2", "us-west-2")]])]})
    r["ExplainDocs"]["Condition"] = "UseModel"
    r["HostProfile"] = resource("IAM::InstanceProfile", Roles=[ref("HostRole")])
    r["PrivateGroup"] = resource("EC2::SecurityGroup", GroupDescription="CS2 with no inbound rules")

    def image(arch):
        return "{{resolve:ssm:/aws/service/canonical/ubuntu/server/24.04/stable/current/" + arch + "/hvm/ebs-gp3/ami-id}}"

    data = {
        "ImageId": {"Fn::If": ["ARM", image("arm64"), image("amd64")]},
        "InstanceType": ref("HostType"),
        "CreditSpecification": {"Fn::If": ["ARM", {"CpuCredits": "standard"}, ref("AWS::NoValue")]},
        "IamInstanceProfile": {"Arn": arn("HostProfile")},
        "MetadataOptions": {"HttpTokens": "required", "HttpPutResponseHopLimit": 1},
        "InstanceInitiatedShutdownBehavior": "stop",
        "Monitoring": {"Enabled": False},
        "NetworkInterfaces": [{"DeviceIndex": 0, "AssociatePublicIpAddress": True, "DeleteOnTermination": True,
                               "Groups": [{"Fn::GetAtt": ["PrivateGroup", "GroupId"]}]}],
        "BlockDeviceMappings": [{"DeviceName": "/dev/sda1", "Ebs": {
            "VolumeType": "gp3", "VolumeSize": {"Fn::If": ["ARM", 95, 80]},
            "Encrypted": True, "DeleteOnTermination": True}}],
        "UserData": bootstrap(),
    }
    r["Launch"] = resource("EC2::LaunchTemplate", LaunchTemplateData=data)
    r["InstanceId"] = resource("EC2::Instance", LaunchTemplate={
        "LaunchTemplateId": ref("Launch"), "Version": {"Fn::GetAtt": ["Launch", "LatestVersionNumber"]}},
        Tags=[{"Key": "Name", "Value": ref("AWS::StackName")}])
    r["InstanceId"]["DependsOn"] = "HostStream"
    r["HostFaults"] = resource("Logs::MetricFilter", LogGroupName=ref("HostLogs"),
        FilterPattern='?"CS2-FAILED" ?"CS2-ETL-FAILED" ?"CS2-LOW-DISK"',
        MetricTransformations=[{"MetricNamespace": ref("AWS::StackName"), "MetricName": "HostFailures",
                                "MetricValue": "1"}])
    for name, namespace, metric, dimensions in (
        ("JobAlarm", ref("AWS::StackName"), "HostFailures", []),
        ("ScheduleAlarm", "AWS/Scheduler", "TargetErrorCount", [{"Name": "ScheduleGroup", "Value": ref("HostHours")}]),
    ):
        r[name] = resource("CloudWatch::Alarm", AlarmName=sub("cs2-v1-ingest-${AWS::StackName}-" + name),
            AlarmActions=[ref("AlertTopic")], Namespace=namespace, MetricName=metric, Dimensions=dimensions,
            Period=300, Statistic="Sum", Threshold=1, ComparisonOperator="GreaterThanOrEqualToThreshold",
            EvaluationPeriods=1, TreatMissingData="notBreaching")
    doc["Outputs"] = {"Host": {"Value": ref("InstanceId")}, "BootLog": {"Value": ref("HostLogs")}}
    return doc


if __name__ == "__main__":
    (ROOT / "infra/cs2-host.json").write_text(json.dumps(host(), indent=2) + "\n", encoding="utf-8")
