import json
import unittest
from unittest.mock import patch

from scripts.local_s3 import LocalS3
from src.lambda_handler import handler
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
