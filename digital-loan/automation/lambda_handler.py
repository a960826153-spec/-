"""Process isolated Team 14 S3 fixtures. No DynamoDB writes."""

from datetime import datetime, timezone
import hashlib
import json
import os
import re
from urllib.parse import unquote_plus

from ocr_v2 import REGION, call_textract, describe_error, make_client


BUCKET = "fincloud-loan-team14-2026"
INPUT = "raw/team14-automation/"
PROCESSED = "processed/team14-automation/"
AUDIT = "audit/team14-automation/"
FIXTURE = re.compile(r"team14-[a-z0-9-]+\.pdf")
MAX_PDF = 5_000_000


def aws_code(exc):
    return getattr(exc, "response", {}).get("Error", {}).get("Code", "")


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def save(s3, key, data, **condition):
    return s3.put_object(Bucket=BUCKET, Key=key,
                         Body=json.dumps(data, ensure_ascii=False).encode("utf-8"),
                         ContentType="application/json", ServerSideEncryption="AES256", **condition)


def process(record, s3, textract, invocation_id):
    item = record.get("s3", {})
    obj = item.get("object", {})
    source = unquote_plus(obj.get("key", ""))
    if (record.get("eventSource") != "aws:s3" or record.get("awsRegion") != REGION
            or not record.get("eventName", "").startswith("ObjectCreated:")
            or item.get("bucket", {}).get("name") != BUCKET or not source.startswith(INPUT)
            or not FIXTURE.fullmatch(source[len(INPUT):])):
        return {"state": "ignored"}
    etag = obj.get("eTag", "").strip('"')
    version = obj.get("versionId")
    if not etag:
        return {"state": "ignored_missing_etag"}
    case_id = hashlib.sha256(f"{BUCKET}\0{source}\0{version or etag}".encode()).hexdigest()
    record_key = f"{PROCESSED}{case_id}.json"
    evidence = {
        "case_id": case_id, "source": source, "source_version": version, "source_etag": etag,
        "event_time": record.get("eventTime"), "sequencer": obj.get("sequencer"),
        "lambda_request_id": invocation_id, "started_utc": utc_now(),
    }
    try:
        claim = save(s3, record_key, {**evidence, "state": "PROCESSING"}, IfNoneMatch="*")
    except Exception as exc:
        if aws_code(exc) in {"PreconditionFailed", "412", "ConditionalRequestConflict", "409"}:
            return {"state": "duplicate", "case_id": case_id}
        raise

    try:
        locator = {"Bucket": BUCKET, "Key": source}
        if version:
            locator["VersionId"] = version
        metadata = s3.head_object(**locator)
        if not 0 < metadata["ContentLength"] <= MAX_PDF:
            raise ValueError("PDF outside the test size limit")
        if metadata["ETag"].strip('"') != etag:
            raise ValueError("The source changed after the S3 event")
        result = call_textract(textract, BUCKET, source, version=version)
        if not version and s3.head_object(**locator)["ETag"].strip('"') != etag:
            raise ValueError("The source changed during OCR")
        final = {**evidence, "state": "COMPLETE", "completed_utc": utc_now(), "ocr": result}
    except Exception as exc:
        final = {**evidence, "state": "FAILED", "completed_utc": utc_now(),
                 "error": describe_error(exc)}
    save(s3, record_key, final, IfMatch=claim["ETag"])
    return {"state": final["state"], "case_id": case_id,
            "status": final.get("ocr", {}).get("result", {}).get("status"),
            "error_code": final.get("error", {}).get("code")}


def lambda_handler(event, context):
    import boto3

    if os.environ.get("AWS_REGION") != REGION:
        raise RuntimeError("Unexpected deployment region")
    s3 = boto3.client("s3", region_name=REGION)
    textract = make_client(REGION)
    results = []
    for item in event.get("Records", []):
        result = process(item, s3, textract, context.aws_request_id)
        print(json.dumps(result, ensure_ascii=False))
        results.append(result)
    return results
