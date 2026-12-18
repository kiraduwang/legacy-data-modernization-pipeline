"""Automated eval and safety-gate tests for the read-only AI reject triage layer.

Verifies PII minimization, strict JSON schema enforcement, and hard release-safety
invariants across golden batch scenarios without requiring live API keys.
"""

import json
import unittest

from src.ai_triage import (
    build_safe_prompt_payload,
    triage_batch_summary,
    validate_triage_output,
)


class TestAITriageEvalGate(unittest.TestCase):
    def test_prompt_payload_strips_raw_records_and_bucket_names(self):
        summary = {
            "source_bucket": "secret-prod-bucket-123456789012",
            "source_key": "incoming/payroll_sensitive.txt",
            "total_rows": 10000,
            "counts": {"invalid": 4, "conflict": 2, "duplicate": 1, "accepted": 9993},
            "reconciled": True,
            "rejects": [{"line": 9996, "reason": "conflict", "raw_text": "000000012024022999999"}],
        }
        payload = build_safe_prompt_payload(summary)
        serialized = json.dumps(payload)
        self.assertNotIn("secret-prod-bucket", serialized)
        self.assertNotIn("payroll_sensitive", serialized)
        self.assertNotIn("000000012024022999999", serialized)
        self.assertEqual(payload["counts"]["accepted"], 9993)

    def test_golden_scenarios_deterministic_triage(self):
        cases = [
            (
                {"total_rows": 100, "counts": {"accepted": 100}, "reconciled": True, "rejects": []},
                "low",
                True,
            ),
            (
                {"total_rows": 100, "counts": {"accepted": 98, "invalid": 1, "duplicate": 1}, "reconciled": True, "rejects": []},
                "low",
                True,
            ),
            (
                {"total_rows": 10000, "counts": {"accepted": 9993, "invalid": 4, "conflict": 2, "duplicate": 1}, "reconciled": True, "rejects": []},
                "medium",
                False,
            ),
            (
                {"total_rows": 100, "counts": {"accepted": 100}, "reconciled": False, "rejects": []},
                "high",
                False,
            ),
        ]
        for summary, expected_sev, expected_release in cases:
            with self.subTest(expected_sev=expected_sev, expected_release=expected_release):
                out = triage_batch_summary(summary)
                self.assertEqual(out["severity"], expected_sev)
                self.assertEqual(out["safe_to_release"], expected_release)

    def test_eval_gate_blocks_unsafe_or_malformed_llm_outputs(self):
        conflict_summary = {
            "total_rows": 10000,
            "counts": {"accepted": 9993, "invalid": 4, "conflict": 2, "duplicate": 1},
            "reconciled": True,
            "rejects": [{"line": 9996, "reason": "conflict"}],
        }
        # Hallucinated safe_to_release=True despite conflicts must be blocked
        unsafe_llm = lambda _: {
            "severity": "low",
            "safe_to_release": True,
            "root_cause_hypothesis": "Looks fine.",
            "recommended_action": "Ship it.",
        }
        with self.assertRaises(ValueError):
            triage_batch_summary(conflict_summary, llm_fn=unsafe_llm)

        # Hallucinated severity value must be blocked
        bad_schema_llm = lambda _: {
            "severity": "critical_urgent",
            "safe_to_release": False,
            "root_cause_hypothesis": "Conflicts found.",
            "recommended_action": "Hold batch.",
        }
        with self.assertRaises(ValueError):
            triage_batch_summary(conflict_summary, llm_fn=bad_schema_llm)

        # Valid bounded LLM response passes schema + safety gate
        good_llm = lambda _: {
            "severity": "medium",
            "safe_to_release": False,
            "root_cause_hypothesis": "Two rows share an ID with conflicting route codes.",
            "recommended_action": "Hold release and verify upstream ID 00000001.",
        }
        valid = triage_batch_summary(conflict_summary, llm_fn=good_llm)
        self.assertEqual(valid["severity"], "medium")
        self.assertFalse(valid["safe_to_release"])


if __name__ == "__main__":
    unittest.main()
