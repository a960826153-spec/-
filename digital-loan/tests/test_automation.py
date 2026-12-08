import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

AUTOMATION = Path(__file__).resolve().parents[1] / "automation"
sys.path.insert(0, str(AUTOMATION))
from lambda_handler import AUDIT, BUCKET, INPUT, PROCESSED, process
from review import log_review
from deploy import same_binding


class AwsError(Exception):
    def __init__(self, code):
        self.response = {"Error": {"Code": code, "Message": code}}


def event():
    return {
        "eventSource": "aws:s3", "awsRegion": "us-east-1", "eventName": "ObjectCreated:Put",
        "s3": {"bucket": {"name": BUCKET},
               "object": {"key": INPUT + "team14-01.pdf", "eTag": "abc", "versionId": "v1"}},
    }


class AutomationTests(unittest.TestCase):
    def setUp(self):
        self.s3, self.ocr = Mock(), Mock()
        self.s3.put_object.return_value = {"ETag": '"claim"'}
        self.s3.head_object.return_value = {"ContentLength": 1234, "ETag": '"abc"'}
        self.ocr.detect_document_text.return_value = {"Blocks": []}

    def test_versioned_event_reads_exact_pdf_and_completes_once(self):
        result = process(event(), self.s3, self.ocr, "lambda-request")
        self.assertEqual(result["state"], "COMPLETE")
        self.ocr.detect_document_text.assert_called_once_with(Document={
            "S3Object": {"Bucket": BUCKET, "Name": INPUT + "team14-01.pdf", "Version": "v1"}
        })
        claim, finish = [call.kwargs for call in self.s3.put_object.call_args_list]
        self.assertEqual(claim["IfNoneMatch"], "*")
        self.assertEqual(finish["IfMatch"], '"claim"')
        self.assertEqual(finish["Key"], PROCESSED + result["case_id"] + ".json")
        self.assertEqual(json.loads(finish["Body"])["lambda_request_id"], "lambda-request")

    def test_duplicate_skips_paid_service(self):
        self.s3.put_object.side_effect = AwsError("PreconditionFailed")
        self.assertEqual(process(event(), self.s3, self.ocr, "duplicate")["state"], "duplicate")
        self.ocr.detect_document_text.assert_not_called()

    def test_other_prefix_is_ignored(self):
        notice = event()
        notice["s3"]["object"]["key"] = "raw/loan_application_1page.pdf"
        self.assertEqual(process(notice, self.s3, self.ocr, "request")["state"], "ignored")
        self.s3.put_object.assert_not_called()

    def test_changed_source_fails_before_textract(self):
        self.s3.head_object.return_value["ETag"] = '"changed"'
        self.assertEqual(process(event(), self.s3, self.ocr, "request")["state"], "FAILED")
        self.ocr.detect_document_text.assert_not_called()

    def test_review_is_conditional_and_uses_aws_identity(self):
        sts = Mock()
        sts.get_caller_identity.return_value = {"Arn": "arn:example:reviewer"}
        record = {"state": "COMPLETE", "source": INPUT + "team14-01.pdf",
                  "ocr": {"result": {"status": "NEEDS_REVIEW"}}}
        audit = log_review(self.s3, sts, "a" * 64, "FIELDS_CHECKED", "Fixture", record, '"result"')
        self.assertEqual(audit["reviewed_by"], "arn:example:reviewer")
        self.assertEqual(audit["result_etag"], "result")
        self.assertEqual(self.s3.put_object.call_args.kwargs["IfNoneMatch"], "*")
        self.assertEqual(self.s3.put_object.call_args.kwargs["Key"], AUDIT + "a" * 64 + ".json")

    def test_s3_trigger_readback_normalizes_filter_case_and_order(self):
        config = {"Id": "s3-trigger", "LambdaFunctionArn": "arn:example",
                  "Events": ["s3:ObjectCreated:*"]}
        request = {**config, "Filter": {"Key": {"FilterRules": [
            {"Name": "prefix", "Value": INPUT}, {"Name": "suffix", "Value": ".pdf"},
        ]}}}
        response = {**config, "Filter": {"Key": {"FilterRules": [
            {"Name": "Suffix", "Value": ".pdf"}, {"Name": "Prefix", "Value": INPUT},
        ]}}}
        self.assertTrue(same_binding(response, request))
        response["Filter"]["Key"]["FilterRules"][0]["Value"] = ".png"
        self.assertFalse(same_binding(response, request))


if __name__ == "__main__":
    unittest.main()
