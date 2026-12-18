import io
import json
import unittest
from unittest.mock import patch

from scripts.generate_sample_batch import serialize_cases
from src.lambda_handler import handler
from verify_migration import build_synthetic_cases


class FakeS3Client:
    def __init__(self, initial_objects=None):
        self.objects = dict(initial_objects or {})

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self.objects[(Bucket, Key)])}

    def put_object(self, Bucket, Key, Body, ContentType=None):
        self.objects[(Bucket, Key)] = Body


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
        fake_s3 = FakeS3Client({("demo-bucket", "incoming/sample_batch.txt"): payload})
        event = self._event("demo-bucket", "incoming/sample_batch.txt")

        first = handler(event, s3_client=fake_s3)
        second = handler(event, s3_client=fake_s3)

        self.assertEqual(first["processed_files"], 1)
        result = first["results"][0]
        self.assertEqual(
            result["counts"],
            {"invalid": 4, "conflict": 2, "duplicate": 1, "accepted": 9993},
        )
        self.assertTrue(result["reconciled"])
        self.assertEqual(result["processed_key"], second["results"][0]["processed_key"])

        summary_bytes = fake_s3.objects[("demo-bucket", result["summary_key"])]
        summary = json.loads(summary_bytes.decode("utf-8"))
        self.assertEqual(len(summary["rejects"]), 7)

    def test_refuses_non_incoming_prefix(self):
        fake_s3 = FakeS3Client({("demo-bucket", "processed/loop.csv"): b"bad"})
        with self.assertRaises(ValueError):
            handler(self._event("demo-bucket", "processed/loop.csv"), s3_client=fake_s3)

    def test_fails_loud_when_reconciliation_fails(self):
        payload = b"000000012024022900001\r\n"
        fake_s3 = FakeS3Client({("demo-bucket", "incoming/one.txt"): payload})
        with patch("src.lambda_handler.reconciles", return_value=False):
            with self.assertRaises(RuntimeError):
                handler(self._event("demo-bucket", "incoming/one.txt"), s3_client=fake_s3)
        self.assertEqual(len(fake_s3.objects), 1)


if __name__ == "__main__":
    unittest.main()
