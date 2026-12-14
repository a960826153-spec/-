"""Private CloudShell review console for synthetic OCR cases."""

import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lambda_handler import AUDIT, BUCKET, PROCESSED, REGION, aws_code, save, utc_now


CASE_ID = re.compile(r"[a-f0-9]{64}")
ACTIONS = ("FIELDS_CHECKED", "SUPPLEMENT_REQUESTED", "ESCALATE")
FIELD_LABELS = {
    "application_id": "申請編號", "applicant_name": "申請人姓名",
    "monthly_income": "每月收入", "monthly_expenses": "每月支出",
    "loan_amount": "申貸金額", "loan_term": "貸款期限",
}


def read_json(s3, key):
    data = s3.get_object(Bucket=BUCKET, Key=key)
    return json.loads(data["Body"].read()), data["ETag"]


def list_cases(s3):
    paginator = s3.get_paginator("list_objects_v2")
    audit_keys = {
        item["Key"] for page in paginator.paginate(Bucket=BUCKET, Prefix=AUDIT)
        for item in page.get("Contents", [])
    }
    for page in paginator.paginate(Bucket=BUCKET, Prefix=PROCESSED):
        for item in page.get("Contents", []):
            record, _ = read_json(s3, item["Key"])
            case = record["case_id"]
            status = record.get("ocr", {}).get("result", {}).get("status", record["state"])
            print(f"{case}  {status:<18}  {record['source']}  "
                  f"{'已覆核' if AUDIT + case + '.json' in audit_keys else '待覆核'}")


def show(s3, case):
    record, etag = read_json(s3, f"{PROCESSED}{case}.json")
    print("來源", record["source"], "| 處理狀態", record["state"])
    if record["state"] == "COMPLETE":
        result = record["ocr"]["result"]
        print("OCR 分流", result["status"])
        for field, info in result["fields"].items():
            score = f"{info['confidence']:.2f}" if info["confidence"] is not None else "—"
            print(f"{FIELD_LABELS[field]}  {info['raw'] or '—'}  信心 {score}")
        for issue in result["issues"]:
            print("疑義", issue["field"] or "文件", issue["code"])
    elif record.get("error"):
        print("錯誤", record["error"]["code"], record["error"]["hint"])
    try:
        existing, _ = read_json(s3, f"{AUDIT}{case}.json")
    except Exception as exc:
        if aws_code(exc) not in {"NoSuchKey", "NotFound", "404"}:
            raise
        existing = None
    if existing:
        print("覆核紀錄", existing["action"], existing["reviewed_utc"], existing["note"])
    return record, etag, existing


def log_review(s3, sts, case, action, note, record, etag):
    if record["state"] != "COMPLETE" or action not in ACTIONS or not 1 <= len(note.strip()) <= 1000:
        raise ValueError("僅能覆核已處理案件，需填寫 1–1000 字的覆核原因")
    actor = sts.get_caller_identity()["Arn"]
    entry = {
        "case_id": case, "action": action, "note": note.strip(),
        "reviewed_by": actor, "reviewed_utc": utc_now(), "result_etag": etag.strip('"'),
        "source": record["source"], "ocr_status": record["ocr"]["result"]["status"],
    }
    save(s3, f"{AUDIT}{case}.json", entry, IfNoneMatch="*")
    return entry


def main():
    import boto3

    parser = argparse.ArgumentParser(description=__doc__)
    command = parser.add_subparsers(dest="command", required=True)
    command.add_parser("list", help="列出虛構案件")
    for name in ("show", "review"):
        sub = command.add_parser(name)
        sub.add_argument("case_id")
    args = parser.parse_args()
    s3 = boto3.client("s3", region_name=REGION)
    if args.command == "list":
        list_cases(s3)
        return
    if not CASE_ID.fullmatch(args.case_id):
        parser.error("案件識別碼須為 64 位小寫十六進位")
    record, etag, existing = show(s3, args.case_id)
    if args.command == "show" or existing or record["state"] != "COMPLETE":
        return
    print("請在 AWS S3 主控台開啟上述來源 PDF，逐欄核對後再選擇結果。")
    print("1 欄位已核對   2 需補件   3 升級人工調查   Enter 退出")
    choice = input("結果：").strip()
    if choice not in {"1", "2", "3"}:
        return
    note = input("覆核原因（虛構案件，請勿輸入客戶資料）：").strip()
    if not note:
        parser.error("需填入覆核原因")
    saved = log_review(s3, boto3.client("sts", region_name=REGION), args.case_id,
                       ACTIONS[int(choice) - 1], note, record, etag)
    print("已記錄", saved["action"], saved["reviewed_utc"])


if __name__ == "__main__":
    main()
