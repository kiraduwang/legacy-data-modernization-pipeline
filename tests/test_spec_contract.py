"""Contract tests locking the documented spec counts and AWS Free-Tier guardrails.

If any future edit changes the README title, synthetic batch counts, S3 prefix rules,
or introduces paid AWS services, these tests fail immediately in CI.
"""

import subprocess
import sys
import unittest
from pathlib import Path

from src.lambda_handler import INCOMING_PREFIX, PROCESSED_PREFIX, REJECTS_PREFIX

ROOT = Path(__file__).resolve().parent.parent


class TestSpecContract(unittest.TestCase):
    def test_readme_title_is_locked(self):
        first_line = (ROOT / "README.md").read_text(encoding="utf-8").splitlines()[0].strip()
        self.assertEqual(first_line, "# Legacy Data Modernization Pipeline")

    def test_verify_migration_cli_output_matches_spec(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "verify_migration.py")],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        out = proc.stdout
        self.assertIn("10000 synthetic rows:", out)
        self.assertIn("'accepted': 9993", out)
        self.assertIn("'invalid': 4", out)
        self.assertIn("'conflict': 2", out)
        self.assertIn("'duplicate': 1", out)
        self.assertIn("PASS: Same accepted output after reordered local replay", out)
        self.assertIn(
            "PASS: Detected deletion, changed field, substituted ID and extra record", out
        )

    def test_failed_checks_still_fail_with_assertions_disabled(self):
        sabotage = (
            "import src.synthetic_batch as batch, verify_migration as verify;"
            "batch.reconciles = lambda db: True;"
            "verify.main()"
        )
        proc = subprocess.run(
            [sys.executable, "-O", "-c", sabotage], cwd=ROOT, capture_output=True, text=True
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("Faults not detected", proc.stderr)

    def test_s3_prefixes_prevent_infinite_loop(self):
        self.assertEqual(INCOMING_PREFIX, "incoming/")
        self.assertEqual(PROCESSED_PREFIX, "processed/")
        self.assertEqual(REJECTS_PREFIX, "rejects/")
        self.assertNotEqual(INCOMING_PREFIX, PROCESSED_PREFIX)
        self.assertNotEqual(INCOMING_PREFIX, REJECTS_PREFIX)

    def test_sam_template_stays_free_tier_and_prefix_scoped(self):
        tpl = (ROOT / "template.yaml").read_text(encoding="utf-8")
        self.assertIn("Runtime: python3.12", tpl)
        self.assertIn("Value: incoming/", tpl)
        self.assertIn("RetentionInDays: 14", tpl)
        self.assertNotIn("AWS::RDS::DBInstance", tpl)
        self.assertNotIn("AWS::EC2::NatGateway", tpl)


if __name__ == "__main__":
    unittest.main()
