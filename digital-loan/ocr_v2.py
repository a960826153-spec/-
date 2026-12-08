"""Read a single S3 PDF with Textract and validate the extracted loan fields."""

import argparse
from dataclasses import asdict, dataclass
from decimal import Decimal
import json
import math
import re
from pathlib import Path
import sys
from time import perf_counter
import unicodedata


REGION = "us-east-1"
BUCKET = "fincloud-loan-team14-2026"
ORIGINAL_KEY = "raw/loan_application_1page.pdf"
CONFIDENCE = 85.0
ROW_TOLERANCE = 0.008
ALIASES = {
    "application_id": ("Application ID", "申請編號"),
    "applicant_name": ("Applicant Name", "申請人姓名"),
    "monthly_income": ("Monthly Income", "每月收入"),
    "monthly_expenses": ("Monthly Expenses", "每月支出"),
    "loan_amount": ("Loan Amount", "申貸金額"),
    "loan_term": ("Loan Term", "貸款期限"),
}
MONEY_FIELDS = {"monthly_income", "monthly_expenses", "loan_amount"}
STATUSES = ("PENDING_REVIEW", "NEEDS_REVIEW", "NEEDS_SUPPLEMENT")
LABELS = {
    re.sub(r"\s+", "", label).casefold(): field
    for field, aliases in ALIASES.items()
    for label in aliases
}
LABEL_PATTERN = re.compile(
    r"^(?P<label>"
    + "|".join(
        r"\s*".join(map(re.escape, label))
        for label in sorted(LABELS, key=len, reverse=True)
    )
    + r")(?=\s|[:=]|$|[^\x00-\x7f]|\d)(?:\s*[:=]\s*|\s*)(?P<value>.*)$",
    re.IGNORECASE,
)
MONEY = re.compile(
    r"(?:(?:新臺幣|新台幣|NT\s*\$|TWD|NTD|\$)\s*)?"
    r"(-?(?:\d{1,3}(?:\s*,\s*\d{3})+|\d+)(?:\.\d{1,2})?)"
    r"\s*(?:元|TWD|NTD)?",
    re.IGNORECASE | re.ASCII,
)
TERM = re.compile(r"(\d+)\s*(個月|个月|月|年|months?|mos?|years?|yrs?)?", re.I | re.ASCII)
ERROR_HINTS = {
    "AccessDeniedException": "檢查 Textract API 與 S3 物件讀取權限",
    "InvalidS3ObjectException": "檢查物件 key、Bucket Region、讀取權限或 KMS 權限",
    "BadDocumentException": "檢查 PDF 是否可開啟、未加密且只有一頁",
    "UnsupportedDocumentException": "確認輸入格式及同步處理條件",
    "DocumentTooLargeException": "檢查同步檔案大小限制",
    "ThrottlingException": "確認帳號的請求配額，稍後重試",
    "ProvisionedThroughputExceededException": "確認帳號的請求配額，稍後重試",
    "NoCredentialsError": "請先登入 AWS CloudShell 或設定授權的 AWS CLI profile",
    "ExpiredTokenException": "請重新登入 AWS 取得有效工作階段",
    "EndpointConnectionError": "檢查網路與 Textract Region",
}


@dataclass(frozen=True)
class Line:
    order: int
    text: str
    confidence: float | None = None
    page: int = 1
    top: float | None = None
    left: float | None = None


def normalize(text):
    return unicodedata.normalize("NFKC", text).strip()


def parse_fields(lines):
    """Associate a label with its inline value or immediately adjacent value line."""
    fields = {}
    pending = None
    for line in lines:
        text = normalize(line.text)
        if not text:
            continue
        label = LABEL_PATTERN.match(text)
        if label:
            lookup = re.sub(r"\s+", "", label["label"]).casefold()
            field = LABELS[lookup]
            candidate = {"raw": label["value"].strip(), "sources": [line]}
            fields.setdefault(field, []).append(candidate)
            pending = (field, candidate) if not candidate["raw"] else None
            continue
        if pending is not None:
            field, candidate = pending
            previous = candidate["sources"][0]
            nearby = (previous.top is None or line.top is None
                      or -ROW_TOLERANCE <= line.top - previous.top <= 0.075)
            if previous.page == line.page and nearby and (
                field == "applicant_name" or re.search(r"\d", text)
            ):
                candidate["raw"] = text
                candidate["sources"].append(line)
            pending = None
    return fields


def convert_value(field, raw):
    """Return canonical text, a decimal amount as a string, or a term in months."""
    if field in MONEY_FIELDS:
        match = MONEY.fullmatch(raw)
        if match is None:
            raise ValueError("invalid_money")
        amount = Decimal(re.sub(r"[,\s]", "", match[1]))
        return format(amount.normalize(), "f") if amount else "0"
    if field == "loan_term":
        match = TERM.fullmatch(raw)
        if match is None:
            raise ValueError("invalid_term")
        unit = (match[2] or "").casefold()
        return int(match[1]) * (12 if unit == "年" or unit.startswith(("yr", "year")) else 1)
    if field == "application_id":
        if not re.fullmatch(r"[A-Z0-9]+(?:[-_][A-Z0-9]+)*", raw.upper(), re.ASCII):
            raise ValueError("invalid_application_id")
        return raw.upper()
    if not any(character.isalpha() for character in raw) or any(
        character.isdigit() for character in raw
    ):
        raise ValueError("invalid_applicant_name")
    return " ".join(raw.split())


def validate_fields(parsed, threshold=CONFIDENCE, *, document_present=True, has_text=True):
    if not math.isfinite(threshold) or not 0 <= threshold <= 100:
        raise ValueError("confidence threshold must be between 0 and 100")
    issues = []
    fields = {}

    def issue(code, field=None):
        issues.append({"code": code, "field": field})

    if not document_present:
        issue("missing_document")
    elif not has_text:
        issue("no_text")
    for field in ALIASES:
        candidates = [item for item in parsed.get(field, []) if item["raw"]]
        if not candidates:
            fields[field] = {"raw": None, "value": None, "confidence": None, "sources": []}
            if document_present and has_text:
                issue("missing_field", field)
            continue
        candidate = candidates[0]
        sources = candidate["sources"]
        scores = [line.confidence for line in sources]
        confidence = min(scores) if all(
            score is not None and math.isfinite(score) and 0 <= score <= 100
            for score in scores
        ) else None
        raw = candidate["raw"]
        value = None
        try:
            value = convert_value(field, raw)
        except ValueError as exc:
            issue(str(exc), field)

        conflicting = False
        for alternative in candidates[1:]:
            if alternative["raw"] == raw:
                continue
            try:
                conflicting |= value is None or convert_value(field, alternative["raw"]) != value
            except ValueError:
                conflicting = True
        if conflicting:
            issue("conflicting_field_values", field)
            value = None
        if confidence is None or confidence < threshold:
            issue("low_confidence", field)
        fields[field] = {
            "raw": raw, "value": value, "confidence": confidence,
            "sources": [line.order for line in sources],
            "alternatives": [
                {"raw": item["raw"], "sources": [line.order for line in item["sources"]]}
                for item in candidates[1:]
            ],
        }

    income = fields["monthly_income"]["value"]
    expenses = fields["monthly_expenses"]["value"]
    amount = fields["loan_amount"]["value"]
    term = fields["loan_term"]["value"]
    if income is not None and Decimal(income) <= 0:
        issue("nonpositive_income", "monthly_income")
    if expenses is not None and Decimal(expenses) < 0:
        issue("negative_expenses", "monthly_expenses")
    if amount is not None and Decimal(amount) <= 0:
        issue("nonpositive_loan_amount", "loan_amount")
    if term is not None and term <= 0:
        issue("nonpositive_loan_term", "loan_term")
    if income is not None and expenses is not None and Decimal(expenses) >= Decimal(income):
        issue("expenses_at_least_income", "monthly_expenses")
    if amount is not None and term and term > 0 and income is not None and expenses is not None:
        disposable = Decimal(income) - Decimal(expenses)
        if disposable > 0 and Decimal(amount) > disposable * term:
            issue("principal_exceeds_disposable_income", "loan_amount")

    if any(item["code"] in {"missing_document", "missing_field"} for item in issues):
        status = "NEEDS_SUPPLEMENT"
    else:
        status = "NEEDS_REVIEW" if issues else "PENDING_REVIEW"
    return {"status": status, "fields": fields, "issues": issues}


def extract_lines(response):
    lines = []
    for block in response.get("Blocks", []):
        if block.get("BlockType") != "LINE" or not block.get("Text"):
            continue
        box = block.get("Geometry", {}).get("BoundingBox", {})
        lines.append(Line(len(lines) + 1, block["Text"], block.get("Confidence"),
                          block.get("Page", 1), box.get("Top"), box.get("Left")))
    return lines


def parse_lines(lines, threshold=CONFIDENCE):
    """Group nearby line tops into rows before ordering each row left to right."""
    if not all(line.top is not None and line.left is not None for line in lines):
        reading_order = lines
    else:
        rows = []
        for line in sorted(lines, key=lambda line: (line.page, line.top, line.left, line.order)):
            if (not rows or line.page != rows[-1][0].page
                    or line.top - rows[-1][0].top > ROW_TOLERANCE):
                rows.append([])
            rows[-1].append(line)
        reading_order = [
            line for row in rows
            for line in sorted(row, key=lambda line: (line.left, line.top, line.order))
        ]
    result = validate_fields(parse_fields(reading_order), threshold, has_text=bool(lines))
    return result, [line.order for line in reading_order]


def call_textract(client, bucket, key, mode="detect", threshold=CONFIDENCE, *, version=None):
    source = {"S3Object": {"Bucket": bucket, "Name": key}}
    if version:
        source["S3Object"]["Version"] = version
    if mode == "detect":
        operation = client.detect_document_text
        options = {}
        version_key = "DetectDocumentTextModelVersion"
    elif mode == "layout":
        operation = client.analyze_document
        options = {"FeatureTypes": ["LAYOUT"]}
        version_key = "AnalyzeDocumentModelVersion"
    else:
        raise ValueError(f"Unknown OCR mode: {mode}")

    started = perf_counter()
    response = operation(Document=source, **options)
    elapsed = round((perf_counter() - started) * 1000, 2)
    lines = extract_lines(response)
    result, reading_order = parse_lines(lines, threshold)
    metadata = response.get("ResponseMetadata", {})
    report = {
        "api_success": True, "mode": mode, "bucket": bucket, "key": key,
        "elapsed_ms": elapsed, "request_id": metadata.get("RequestId"),
        "model_version": response.get(version_key), "line_count": len(lines),
        "lines": [asdict(line) for line in lines],
        "parse_line_order": reading_order,
        "result": result,
    }
    if mode == "layout":
        report["layout"] = [
            {"id": block.get("Id"), "type": block["BlockType"],
             "confidence": block.get("Confidence"), "page": block.get("Page", 1),
             "related_ids": [item for relation in block.get("Relationships", [])
                             for item in relation.get("Ids", [])]}
            for block in response.get("Blocks", [])
            if block.get("BlockType", "").startswith("LAYOUT_")
        ]
    return report


def describe_error(exc):
    error = getattr(exc, "response", {}).get("Error", {})
    code = error.get("Code", type(exc).__name__)
    return {"code": code, "message": error.get("Message", str(exc)),
            "hint": ERROR_HINTS.get(code, "確認 CLI 參數、登入狀態與 AWS 錯誤訊息")}


def make_client(region):
    import boto3
    from botocore.config import Config

    return boto3.client(
        "textract", region_name=region,
        config=Config(retries={"total_max_attempts": 1}, connect_timeout=10, read_timeout=45),
    )


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def add_aws_options(parser):
    parser.add_argument("--region", default=REGION)
    parser.add_argument("--bucket", default=BUCKET)
    parser.add_argument("--mode", choices=("detect", "layout"), default="detect")
    parser.add_argument("--confidence", type=float, default=CONFIDENCE)
    parser.add_argument("--approved", action="store_true",
                        help="確認已核准這次可能計費的 Textract 呼叫")


def check_aws_options(parser, args):
    if not args.approved:
        parser.error("執行可能產生費用，請取得核准後加上 --approved。")
    if not math.isfinite(args.confidence) or not 0 <= args.confidence <= 100:
        parser.error("--confidence 必須介於 0 和 100。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_aws_options(parser)
    parser.add_argument("--key", default=ORIGINAL_KEY)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    check_aws_options(parser, args)
    try:
        result = call_textract(make_client(args.region), args.bucket, args.key,
                               args.mode, args.confidence)
    except Exception as exc:
        result = {"api_success": False, "mode": args.mode, "bucket": args.bucket,
                  "key": args.key, "error": describe_error(exc)}
    result["region"] = args.region
    result["confidence_threshold"] = args.confidence
    if args.output:
        write_json(args.output, result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["api_success"] else 1


if __name__ == "__main__":
    sys.exit(main())
