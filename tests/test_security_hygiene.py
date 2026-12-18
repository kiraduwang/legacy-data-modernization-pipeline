"""Automated security hardening and OpSec leak checks.

Runs locally and in GitHub Actions CI to catch leaked AWS credentials/account IDs
and verify S3 encryption, TLS-only transport, least-privilege IAM, and Lambda input guards.
"""

import io
import re
import unittest
from pathlib import Path

from src.lambda_handler import MAX_INPUT_BYTES, handler

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {".git", ".aws-sam", "__pycache__", "reports"}
AWS_KEY_PATTERN = re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")
AWS_SECRET_PATTERN = re.compile(r"aws_secret_access_key\s*=", re.IGNORECASE)
RAW_ACCOUNT_ARN_PATTERN = re.compile(r"arn:aws:[a-z0-9-]+:[a-z0-9-]*:\d{12}:")
RAW_BUCKET_ACCOUNT_PATTERN = re.compile(r"-data-\d{12}\b")


class FakeS3Oversized:
    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(b"0" * (MAX_INPUT_BYTES + 10))}

    def put_object(self, **kwargs):
        raise AssertionError("Should not write output on oversized input")


class TestSecurityAndOpSec(unittest.TestCase):
    def test_no_leaked_aws_keys_or_account_arns_in_repo(self):
        for path in ROOT.rglob("*"):
            if not path.is_file() or any(part in SKIP_DIRS for part in path.relative_to(ROOT).parts):
                continue
            if path.name == "test_security_hygiene.py":
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            self.assertIsNone(AWS_KEY_PATTERN.search(text), f"Possible AWS key in {path}")
            self.assertIsNone(AWS_SECRET_PATTERN.search(text), f"Possible AWS secret in {path}")
            self.assertIsNone(
                RAW_ACCOUNT_ARN_PATTERN.search(text),
                f"Unredacted 12-digit AWS account ARN in {path}",
            )
            self.assertIsNone(
                RAW_BUCKET_ACCOUNT_PATTERN.search(text),
                f"Unredacted 12-digit AWS account ID in bucket name in {path}",
            )

    def test_sam_template_enforces_encryption_tls_and_public_block(self):
        tpl = (ROOT / "template.yaml").read_text(encoding="utf-8")
        self.assertIn("SSEAlgorithm: AES256", tpl)
        self.assertIn("BlockPublicAcls: true", tpl)
        self.assertIn("BlockPublicPolicy: true", tpl)
        self.assertIn("IgnorePublicAcls: true", tpl)
        self.assertIn("RestrictPublicBuckets: true", tpl)
        self.assertIn("DenyInsecureTransport", tpl)
        self.assertIn("aws:SecureTransport: false", tpl)
        self.assertNotIn("Action: s3:*\n              Resource: \"*\"", tpl)

    def test_lambda_blocks_path_traversal_and_oversized_inputs(self):
        traversal_event = {
            "Records": [
                {"s3": {"bucket": {"name": "b"}, "object": {"key": "incoming/../processed/x.txt"}}}
            ]
        }
        with self.assertRaises(ValueError):
            handler(traversal_event, s3_client=FakeS3Oversized())

        oversized_event = {
            "Records": [
                {"s3": {"bucket": {"name": "b"}, "object": {"key": "incoming/huge.txt"}}}
            ]
        }
        with self.assertRaises(ValueError):
            handler(oversized_event, s3_client=FakeS3Oversized())


if __name__ == "__main__":
    unittest.main()
