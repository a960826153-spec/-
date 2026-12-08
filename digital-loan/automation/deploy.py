"""Create an isolated demonstration Lambda and S3 notification."""

import argparse
from base64 import b64encode
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sys
from zipfile import ZipFile, ZipInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lambda_handler import BUCKET, INPUT, REGION, aws_code

NAME = "team14-ocr-automation"
NOTIFICATION = "team14-ocr-automation-pdf"
LOG_GROUP = "/aws/lambda/" + NAME
ROOT = Path(__file__).resolve().parents[1]
NOTIFICATION_TYPES = ("LambdaFunctionConfigurations", "QueueConfigurations",
                      "TopicConfigurations", "EventBridgeConfiguration")


def bucket_events(s3):
    result = s3.get_bucket_notification_configuration(Bucket=BUCKET)
    return {key: result[key] for key in NOTIFICATION_TYPES if key in result}


def same_binding(actual, expected):
    def filters(binding):
        rules = binding.get("Filter", {}).get("Key", {}).get("FilterRules", [])
        return sorted((rule["Name"].lower(), rule["Value"]) for rule in rules)

    return (
        actual.get("Id") == expected["Id"]
        and actual.get("LambdaFunctionArn") == expected["LambdaFunctionArn"]
        and sorted(actual.get("Events", [])) == sorted(expected["Events"])
        and filters(actual) == filters(expected)
    )


def function_archive():
    buffer = BytesIO()
    with ZipFile(buffer, "w") as package:
        package.writestr(ZipInfo("ocr_v2.py"), (ROOT / "ocr_v2.py").read_bytes())
        package.writestr(ZipInfo("lambda_handler.py"),
                         (ROOT / "automation" / "lambda_handler.py").read_bytes())
    return buffer.getvalue()


def deploy(session, role_arn):
    s3 = session.client("s3")
    lam = session.client("lambda")
    logs = session.client("logs")
    account = session.client("sts").get_caller_identity()["Account"]
    if role_arn != f"arn:aws:iam::{account}:role/LabRole":
        raise ValueError("Provide the existing LabRole from the current Learner Lab account.")
    initial = bucket_events(s3)
    code = function_archive()
    try:
        function = lam.get_function_configuration(FunctionName=NAME)
    except Exception as exc:
        if aws_code(exc) != "ResourceNotFoundException":
            raise
        function = lam.create_function(
            FunctionName=NAME, Runtime="python3.12", Role=role_arn,
            Handler="lambda_handler.lambda_handler", Code={"ZipFile": code},
            Timeout=55, MemorySize=256, Architectures=["x86_64"],
            Description="Team 14 synthetic single-page PDF OCR in an isolated prefix",
            Tags={"Project": "fincloud-team14", "Data": "synthetic-only"},
        )
    else:
        expected_hash = b64encode(sha256(code).digest()).decode("ascii")
        if function.get("CodeSha256") != expected_hash or function.get("Role") != role_arn:
            raise RuntimeError(f"{NAME} exists with different code or a different role.")
    lam.get_waiter("function_active_v2").wait(FunctionName=NAME, WaiterConfig={"Delay": 2, "MaxAttempts": 30})
    lam.put_function_event_invoke_config(FunctionName=NAME, MaximumRetryAttempts=0,
                                         MaximumEventAgeInSeconds=60)
    try:
        logs.create_log_group(logGroupName=LOG_GROUP)
    except Exception as exc:
        if aws_code(exc) != "ResourceAlreadyExistsException":
            raise
    logs.put_retention_policy(logGroupName=LOG_GROUP, retentionInDays=14)
    bucket_arn = f"arn:aws:s3:::{BUCKET}"
    try:
        lam.add_permission(FunctionName=NAME, StatementId=NOTIFICATION,
                           Action="lambda:InvokeFunction", Principal="s3.amazonaws.com",
                           SourceArn=bucket_arn, SourceAccount=account)
    except Exception as exc:
        if aws_code(exc) != "ResourceConflictException":
            raise
        policy = json.loads(lam.get_policy(FunctionName=NAME)["Policy"])
        matching = next((rule for rule in policy["Statement"] if rule["Sid"] == NOTIFICATION), {})
        conditions = matching.get("Condition", {})
        source = conditions.get("ArnLike", {}).get("AWS:SourceArn")
        owner = conditions.get("StringEquals", {}).get("AWS:SourceAccount")
        if (source != bucket_arn or owner != account
                or matching.get("Principal") != {"Service": "s3.amazonaws.com"}
                or matching.get("Action") != "lambda:InvokeFunction"):
            raise RuntimeError("An existing invocation statement has different permissions.") from exc
    if bucket_events(s3) != initial:
        raise RuntimeError("The bucket notification configuration changed during deployment.")
    binding = {
        "Id": NOTIFICATION, "LambdaFunctionArn": function["FunctionArn"],
        "Events": ["s3:ObjectCreated:*"],
        "Filter": {"Key": {"FilterRules": [{"Name": "prefix", "Value": INPUT},
                                          {"Name": "suffix", "Value": ".pdf"}]}},
    }
    prior = initial.get("LambdaFunctionConfigurations", [])
    if not any(same_binding(item, binding) for item in prior):
        if any(item["Id"] == NOTIFICATION for item in prior):
            raise RuntimeError("The existing notification has different settings.")
        updated = {**initial, "LambdaFunctionConfigurations": [*prior, binding]}
        s3.put_bucket_notification_configuration(Bucket=BUCKET, NotificationConfiguration=updated)
    if not any(same_binding(item, binding) for item in
               bucket_events(s3).get("LambdaFunctionConfigurations", [])):
        raise RuntimeError("The new trigger was not found during read-back.")
    print(json.dumps({"function": NAME, "region": REGION, "prefix": INPUT,
                      "log_retention_days": 14, "notifications_before": initial,
                      "notification": binding}, indent=2))


def main():
    import boto3

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role-arn", required=True)
    parser.add_argument("--approved", action="store_true")
    args = parser.parse_args()
    if not args.approved:
        parser.error("This creates AWS resources and changes the S3 event configuration.")
    deploy(boto3.Session(region_name=REGION), args.role_arn)


if __name__ == "__main__":
    main()
