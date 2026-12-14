import hashlib
import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import Mock

from ocr_v2 import ALIASES, Line, call_textract, describe_error, parse_fields, parse_lines, validate_fields


EVALUATION = Path(__file__).resolve().parents[1] / "ocr-evaluation"
spec = importlib.util.spec_from_file_location("evaluate", EVALUATION / "evaluate.py")
evaluate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evaluate)

STANDARD = [
    "申請編號：T14-SYN-001", "申請人姓名：虛構測試員A", "每月收入：新臺幣 50,000 元",
    "每月支出：NT $ 24,000", "申貸金額：TWD 300,000.00", "貸款期限：3 年",
]


def check(texts, confidence=98):
    lines = [Line(index, text, confidence) for index, text in enumerate(texts, 1)]
    return validate_fields(parse_fields(lines), has_text=bool(lines))


class ParsingTests(unittest.TestCase):
    def test_traditional_chinese_and_currency(self):
        result = check(STANDARD)
        self.assertEqual(result["status"], "PENDING_REVIEW")
        self.assertEqual(result["fields"]["loan_amount"]["value"], "300000")
        self.assertEqual(result["fields"]["loan_term"]["value"], 36)

    def test_english_with_wrapped_and_spaced_labels(self):
        result = check([
            "Loan Term  18 months", "Applicant Name", "Fictional Applicant Q",
            "Application ID : test-007", "Monthly Expenses      0",
            "Monthly   Income：４５，０００", "Loan Amount", "$50,000.50",
        ])
        self.assertEqual(result["status"], "PENDING_REVIEW")
        self.assertEqual(result["fields"]["application_id"]["value"], "TEST-007")
        self.assertEqual(result["fields"]["loan_amount"]["value"], "50000.5")
        self.assertEqual(result["fields"]["loan_amount"]["sources"], [7, 8])

    def test_missing_field_takes_priority_over_low_confidence(self):
        result = check(STANDARD[:-1], 80)
        self.assertEqual(result["status"], "NEEDS_SUPPLEMENT")
        self.assertIn({"code": "missing_field", "field": "loan_term"}, result["issues"])

    def test_original_applicant_type_is_not_an_applicant_name(self):
        result = check([
            "Application ID: LOAN001", "Applicant Name: Test User A", "Applicant Type: Individual",
            "Monthly Income: 50000", "Monthly Expenses: 20000",
            "Loan Amount: 300000", "Loan Term: 36",
        ])
        self.assertEqual(result["status"], "PENDING_REVIEW")
        self.assertEqual(result["fields"]["applicant_name"]["value"], "Test User A")

    def test_missing_document_vs_unreadable_document(self):
        self.assertEqual(validate_fields({}, document_present=False)["status"], "NEEDS_SUPPLEMENT")
        self.assertEqual(check([])["status"], "NEEDS_REVIEW")

    def test_missing_or_low_confidence(self):
        for confidence in (None, 84.99):
            with self.subTest(confidence=confidence):
                self.assertEqual(check(STANDARD, confidence)["status"], "NEEDS_REVIEW")
        self.assertEqual(check(STANDARD, 85)["status"], "PENDING_REVIEW")

    def test_invalid_money_is_review_not_supplement(self):
        result = check(STANDARD[:4] + ["申貸金額：3O0,000"] + STANDARD[-1:])
        self.assertEqual(result["status"], "NEEDS_REVIEW")
        self.assertEqual(result["fields"]["loan_amount"]["raw"], "3O0,000")
        self.assertIn({"code": "invalid_money", "field": "loan_amount"}, result["issues"])

    def test_cross_checks(self):
        for index, text, expected in (
            (2, "每月收入：0", "nonpositive_income"),
            (3, "每月支出：60,000", "expenses_at_least_income"),
            (3, "每月支出：-100", "negative_expenses"),
            (4, "申貸金額：990,000", "principal_exceeds_disposable_income"),
            (5, "貸款期限：0 個月", "nonpositive_loan_term"),
        ):
            with self.subTest(rule=expected):
                items = STANDARD.copy()
                items[index] = text
                result = check(items)
                self.assertEqual(result["status"], "NEEDS_REVIEW")
                self.assertIn(expected, {item["code"] for item in result["issues"]})

    def test_duplicate_normalized_values_and_conflicts(self):
        self.assertEqual(check(STANDARD + ["Monthly Income: 50000"])["status"], "PENDING_REVIEW")
        result = check(STANDARD + ["Monthly Income: 45000"])
        self.assertEqual(result["status"], "NEEDS_REVIEW")
        self.assertIsNone(result["fields"]["monthly_income"]["value"])

    def test_value_never_crosses_page_or_large_gap(self):
        for page, top in ((2, 0.15), (1, 0.4)):
            with self.subTest(page=page, top=top):
                lines = [Line(1, "Applicant Name:", 92, 1, 0.1),
                         Line(2, "Unrelated heading", 96, page, top)]
                self.assertEqual(parse_fields(lines)["applicant_name"][0]["raw"], "")

    def test_row_aligns_value_slightly_above_its_label(self):
        lines = [
            Line(1, "Fictional Applicant H", 96, top=0.284, left=0.48),
            Line(2, "Applicant Name:", 98, top=0.286, left=0.10),
            Line(3, "Loan Term:", 90, top=0.516, left=0.10),
            Line(4, "48 months", 91, top=0.514, left=0.48),
        ]
        result, order = parse_lines(lines)
        self.assertEqual(order, [2, 1, 3, 4])
        self.assertEqual(result["fields"]["applicant_name"]["value"], "Fictional Applicant H")
        self.assertEqual(result["fields"]["loan_term"]["value"], 48)


class TextractTests(unittest.TestCase):
    def test_both_modes_and_response_order(self):
        client = Mock()
        response = {"Blocks": [
            {"BlockType": "PAGE"},
            {"BlockType": "LAYOUT_TEXT", "Id": "layout-block", "Confidence": 99,
             "Relationships": [{"Type": "CHILD", "Ids": ["text-line"]}]},
            {"BlockType": "LINE", "Text": "50,000", "Confidence": 92.5,
             "Geometry": {"BoundingBox": {"Top": 0.301, "Left": 0.51}}},
            {"BlockType": "WORD", "Text": "ignored"},
            {"BlockType": "LINE", "Text": "Monthly Income:", "Confidence": 90,
             "Geometry": {"BoundingBox": {"Top": 0.301, "Left": 0.09}}},
        ]}
        client.detect_document_text.return_value = response
        client.analyze_document.return_value = response
        source = {"S3Object": {"Bucket": "bucket", "Name": "raw/file.pdf"}}
        for mode in ("detect", "layout"):
            with self.subTest(mode=mode):
                got = call_textract(client, "bucket", "raw/file.pdf", mode)
                self.assertTrue(got["api_success"])
                self.assertEqual(got["line_count"], 2)
                self.assertEqual(got["lines"][0]["text"], "50,000")
                self.assertEqual(got["parse_line_order"], [2, 1])
                self.assertEqual(got["result"]["fields"]["monthly_income"]["confidence"], 90)
        self.assertEqual(got["layout"][0]["related_ids"], ["text-line"])
        client.detect_document_text.assert_called_once_with(Document=source)
        client.analyze_document.assert_called_once_with(Document=source, FeatureTypes=["LAYOUT"])

    def test_error_hint(self):
        exc = RuntimeError("object not accessible")
        exc.response = {"Error": {"Code": "InvalidS3ObjectException", "Message": str(exc)}}
        result = describe_error(exc)
        self.assertEqual(result["code"], "InvalidS3ObjectException")
        self.assertIn("Bucket Region", result["hint"])


class BenchmarkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = json.loads((EVALUATION / "ground_truth.json").read_text(encoding="utf-8"))

    def test_all_twenty_source_cases_route_as_designed_without_ocr(self):
        self.assertEqual(len(self.cases), 20)
        self.assertEqual(len({case["document"] for case in self.cases}), 20)
        for case in self.cases:
            with self.subTest(document=case["document"]):
                pdf = EVALUATION / "documents" / case["document"]
                self.assertEqual(hashlib.sha256(pdf.read_bytes()).hexdigest(), case["sha256"])
                alias = 1 if case["language"] == "zh" else 0
                result = check([f"{ALIASES[field][alias]}: {value}"
                                for field, value in case["printed"].items()])
                self.assertEqual(result["status"], case["expected_status_from_source"])
                for field in ALIASES:
                    expected = "correct" if field in case["present_fields"] else "correctly_absent"
                    self.assertEqual(evaluate.score_field(case, field, result["fields"][field]), expected)

    def test_denominators_and_missing_ocr(self):
        success, absent, failure = self.cases[0], self.cases[10], self.cases[11]
        attempts = {
            success["document"]: {"api_success": True, "elapsed_ms": 123, "line_count": 5,
                                  "result": check(STANDARD[:-1])},
            absent["document"]: {"api_success": True, "elapsed_ms": 234, "line_count": 5,
                                 "result": check([f"{ALIASES[field][1]}: {value}"
                                                  for field, value in absent["printed"].items()])},
            failure["document"]: {"api_success": False, "error": {"code": "BadDocumentException"}},
        }
        summary, details = evaluate.summarize(self.cases, attempts)
        self.assertEqual(summary["not_attempted"], 17)
        self.assertEqual(summary["api_success"], 2)
        self.assertEqual(summary["field_expected"], 11)
        self.assertAlmostEqual(summary["ocr_missing_required_rate"], 1 / 11)
        self.assertAlmostEqual(summary["source_missing_required_rate"], 1 / 12)
        self.assertEqual(summary["failure_events"]["API: BadDocumentException"], 1)
        self.assertEqual(len(details), 12)

    def test_no_aws_observations_yields_no_accuracy(self):
        summary, details = evaluate.summarize(self.cases, {})
        self.assertIsNone(summary["field_accuracy"])
        self.assertIsNone(summary["api_latency_ms"])
        self.assertEqual(summary["statuses"], {})
        self.assertEqual(details, [])


if __name__ == "__main__":
    unittest.main()
