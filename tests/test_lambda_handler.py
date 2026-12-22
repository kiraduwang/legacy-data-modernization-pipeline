import hashlib
import json
import unittest
from unittest.mock import patch

from scripts.local_s3 import LocalS3
from src.lambda_handler import MAX_SUMMARY_REJECTS, handler
from src.synthetic_batch import build_synthetic_cases, serialize_cases


class TestLambdaHandler(unittest.TestCase):
    def _event(self, bucket, key):
        return {
            "Records": [
                {
                    "s3": {
                        "bucket": {"name": bucket},
                        "object": {"key": key},
                    }
                }
            ]
        }

    def test_processes_incoming_batch_and_is_idempotent(self):
        payload = serialize_cases(build_synthetic_cases())
        fake_s3 = LocalS3({("demo-bucket", "incoming/sample_batch.txt"): payload})
        event = self._event("demo-bucket", "incoming/sample_batch.txt")

        first = handler(event, s3_client=fake_s3)
        csv_first = fake_s3.objects[("demo-bucket", first["results"][0]["processed_key"])]
        summary_first = fake_s3.objects[("demo-bucket", first["results"][0]["summary_key"])]

        second = handler(event, s3_client=fake_s3)
        result = first["results"][0]
        csv_second = fake_s3.objects[("demo-bucket", second["results"][0]["processed_key"])]
        summary_second = fake_s3.objects[("demo-bucket", second["results"][0]["summary_key"])]

        self.assertEqual(first["processed_files"], 1)
        self.assertEqual(
            result["counts"],
            {"invalid": 4, "conflict": 2, "duplicate": 1, "accepted": 9993},
        )
        self.assertTrue(result["reconciled"])
        self.assertEqual(result["processed_key"], second["results"][0]["processed_key"])
        self.assertEqual(result["summary_key"], second["results"][0]["summary_key"])
        self.assertEqual(csv_first, csv_second)
        self.assertEqual(summary_first, summary_second)

        summary = json.loads(summary_first.decode("utf-8"))
        self.assertEqual(summary["input_sha256"], hashlib.sha256(payload).hexdigest())
        self.assertEqual(summary["output_csv_sha256"], hashlib.sha256(csv_first).hexdigest())
        self.assertEqual(len(summary["rejects"]), 7)
        self.assertFalse(summary["rejects_truncated"])

    def test_identical_bytes_under_different_source_keys_preserve_audit_provenance(self):
        payload = b"000000012024022900001\r\n"
        fake_s3 = LocalS3(
            {
                ("demo-bucket", "incoming/a.txt"): payload,
                ("demo-bucket", "incoming/b.txt"): payload,
            }
        )
        first = handler(self._event("demo-bucket", "incoming/a.txt"), s3_client=fake_s3)["results"][0]
        second = handler(self._event("demo-bucket", "incoming/b.txt"), s3_client=fake_s3)["results"][0]

        self.assertEqual(first["processed_key"], second["processed_key"])
        self.assertNotEqual(first["summary_key"], second["summary_key"])
        summary_a = json.loads(fake_s3.objects[("demo-bucket", first["summary_key"])])
        summary_b = json.loads(fake_s3.objects[("demo-bucket", second["summary_key"])])
        self.assertEqual(summary_a["source_key"], "incoming/a.txt")
        self.assertEqual(summary_b["source_key"], "incoming/b.txt")

    def test_rejects_excessive_row_count_below_byte_limit(self):
        payload = b"\n" * 50
        fake_s3 = LocalS3({("demo-bucket", "incoming/many_newlines.txt"): payload})
        with patch("src.lambda_handler.MAX_INPUT_ROWS", 10):
            with self.assertRaises(ValueError):
                handler(self._event("demo-bucket", "incoming/many_newlines.txt"), s3_client=fake_s3)

    def test_caps_inline_rejects_in_summary_json(self):
        payload = b"bad\n" * (MAX_SUMMARY_REJECTS + 25)
        fake_s3 = LocalS3({("demo-bucket", "incoming/all_bad.txt"): payload})
        result = handler(self._event("demo-bucket", "incoming/all_bad.txt"), s3_client=fake_s3)["results"][0]
        summary = json.loads(fake_s3.objects[("demo-bucket", result["summary_key"])])
        self.assertEqual(summary["total_rejects"], MAX_SUMMARY_REJECTS + 25)
        self.assertEqual(len(summary["rejects"]), MAX_SUMMARY_REJECTS)
        self.assertTrue(summary["rejects_truncated"])

    def test_second_upload_failure_leaves_no_completion_summary(self):
        payload = b"000000012024022900001\r\n"

        class FailOnSummaryS3(LocalS3):
            def put_object(self, Bucket, Key, Body, ContentType=None):
                if Key.startswith("rejects/"):
                    raise OSError("Simulated summary write failure")
                super().put_object(Bucket=Bucket, Key=Key, Body=Body, ContentType=ContentType)

        fake_s3 = FailOnSummaryS3({("demo-bucket", "incoming/one.txt"): payload})
        with self.assertRaises(OSError):
            handler(self._event("demo-bucket", "incoming/one.txt"), s3_client=fake_s3)
        self.assertFalse(any(k.startswith("rejects/") for _, k in fake_s3.objects))

    def test_bare_carriage_return_does_not_start_a_new_row(self):
        payload = b"000000012024022900001\r000000022024022900002\r\n"
        fake_s3 = LocalS3({("demo-bucket", "incoming/one.txt"): payload})
        result = handler(self._event("demo-bucket", "incoming/one.txt"), s3_client=fake_s3)
        self.assertEqual(result["results"][0]["total_rows"], 1)
        self.assertEqual(result["results"][0]["counts"], {"invalid": 1, "accepted": 0})

    def test_refuses_non_incoming_prefix(self):
        fake_s3 = LocalS3({("demo-bucket", "processed/loop.csv"): b"bad"})
        with self.assertRaises(ValueError):
            handler(self._event("demo-bucket", "processed/loop.csv"), s3_client=fake_s3)

    def test_fails_loud_when_reconciliation_fails(self):
        payload = b"000000012024022900001\r\n"
        fake_s3 = LocalS3({("demo-bucket", "incoming/one.txt"): payload})
        with patch("src.lambda_handler.reconciles", return_value=False):
            with self.assertRaises(RuntimeError):
                handler(self._event("demo-bucket", "incoming/one.txt"), s3_client=fake_s3)
        self.assertEqual(len(fake_s3.objects), 1)


if __name__ == "__main__":
    unittest.main()
