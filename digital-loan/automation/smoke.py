"""Upload two fictional PDFs and wait for the real S3-to-Lambda output."""

import argparse
import json
from pathlib import Path
import sys
import time
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lambda_handler import BUCKET, INPUT, PROCESSED, REGION
from review import read_json


FIXTURES = ("team14-01.pdf", "team14-11.pdf")
DOCUMENTS = Path(__file__).resolve().parents[1] / "ocr-evaluation" / "documents"


def run(s3):
    tag = uuid4().hex[:10]
    keys = [
        (name, f"{INPUT}{name[:-4]}-{tag}.pdf")
        for name in FIXTURES
    ]
    for name, key in keys:
        s3.put_object(Bucket=BUCKET, Key=key, Body=(DOCUMENTS / name).read_bytes(),
                      ContentType="application/pdf", ServerSideEncryption="AES256", IfNoneMatch="*")
        print(f"Uploaded {key}", file=sys.stderr)
    targets = {key for _, key in keys}
    outcomes = {}
    deadline = time.monotonic() + 95
    paginator = s3.get_paginator("list_objects_v2")
    while time.monotonic() < deadline and len(outcomes) < len(targets):
        for page in paginator.paginate(Bucket=BUCKET, Prefix=PROCESSED):
            for entry in page.get("Contents", []):
                result, _ = read_json(s3, entry["Key"])
                if result["source"] in targets and result["state"] in {"COMPLETE", "FAILED"}:
                    outcomes[result["source"]] = result
        if len(outcomes) < len(targets):
            time.sleep(3)
    print(json.dumps({"uploaded": sorted(targets), "outcomes": outcomes}, ensure_ascii=False, indent=2))
    return 0 if len(outcomes) == len(targets) and all(
        item["state"] == "COMPLETE" for item in outcomes.values()
    ) else 1


def main():
    import boto3

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--approved", action="store_true")
    args = parser.parse_args()
    if not args.approved:
        parser.error("Uploading the demo files will trigger two OCR runs.")
    return run(boto3.client("s3", region_name=REGION))


if __name__ == "__main__":
    sys.exit(main())
