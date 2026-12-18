"""Automated eval and safety-gate tests for the read-only AI reject triage layer.

Verifies PII minimization, strict JSON schema enforcement, and hard release-safety
invariants across golden batch scenarios without requiring live API keys.
"""

import io
import json
import os
import unittest
import urllib.error
from unittest.mock import patch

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

    def test_batch_with_no_accepted_rows_is_never_released(self):
        for counts in ({"accepted": 0}, {"accepted": 0, "invalid": 100}):
            with self.subTest(counts=counts):
                out = triage_batch_summary({"total_rows": 100, "counts": counts, "reconciled": True})
                self.assertEqual(out["severity"], "high")
                self.assertFalse(out["safe_to_release"])

    @patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"})
    def test_live_api_answer_is_used_when_valid(self):
        answer = {
            "severity": "medium",
            "safe_to_release": True,
            "root_cause_hypothesis": "From the API.",
            "recommended_action": "Release.",
        }
        with patch("urllib.request.urlopen", return_value=self._api_response(json.dumps(answer))):
            self.assertEqual(triage_batch_summary(self._clean_summary()), answer)

    @patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"})
    def test_live_api_failure_falls_back_to_rules(self):
        failures = {
            "offline": {"side_effect": urllib.error.URLError("offline")},
            "not JSON": {"return_value": self._api_response("Looks fine to me.")},
            "missing keys": {"return_value": self._api_response("{}")},
        }
        for name, behavior in failures.items():
            with self.subTest(name), patch("urllib.request.urlopen", **behavior):
                with self.assertLogs("src.ai_triage", level="WARNING"):
                    out = triage_batch_summary(self._clean_summary())
                self.assertEqual(out["severity"], "low")
                self.assertTrue(out["safe_to_release"])

    @staticmethod
    def _clean_summary():
        return {"total_rows": 100, "counts": {"accepted": 100}, "reconciled": True}

    @staticmethod
    def _api_response(text):
        content = [{"type": "thinking", "thinking": ""}, {"type": "text", "text": text}]
        return io.BytesIO(json.dumps({"content": content}).encode("utf-8"))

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
