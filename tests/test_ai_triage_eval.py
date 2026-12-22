"""Automated eval and safety-gate tests for the read-only AI reject triage layer.

Verifies payload allowlisting, exact response field validation, and release-safety
invariants across golden batch scenarios without requiring live API keys.
"""

import io
import json
import os
import unittest
import urllib.error
from unittest.mock import patch

from src.ai_triage import build_safe_prompt_payload, deterministic_triage, triage_batch_summary


class TestAITriageEvalGate(unittest.TestCase):
    def setUp(self):
        # A real key on the developer's machine must never trigger paid API calls from tests.
        environment = patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("ANTHROPIC_API_KEY", None)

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

    def test_prompt_payload_rejects_malformed_types_and_unlisted_keys(self):
        bad_summaries = [
            {"total_rows": 10, "counts": {"accepted": 10}, "reconciled": "false"},
            {"total_rows": 10, "counts": {"accepted": 10, "raw_secret": 1}, "reconciled": True},
            {
                "total_rows": 10,
                "counts": {"accepted": 9, "invalid": 1},
                "reconciled": True,
                "rejects": [{"line": 1, "reason": "raw-record-leak"}],
            },
            # Contradictory total_rows vs counts + conflicting reject samples
            {
                "total_rows": 3,
                "counts": {"accepted": 1},
                "reconciled": True,
                "rejects": [
                    {"line": 2, "reason": "conflict"},
                    {"line": 3, "reason": "conflict"},
                ],
            },
            # Reject sample exceeds counts[reason]
            {
                "total_rows": 2,
                "counts": {"accepted": 1, "invalid": 1},
                "reconciled": True,
                "rejects": [{"line": 2, "reason": "conflict"}],
            },
            # Reject line out of bounds (0 or > total_rows)
            {
                "total_rows": 2,
                "counts": {"accepted": 1, "invalid": 1},
                "reconciled": True,
                "rejects": [{"line": 0, "reason": "invalid"}],
            },
            # Duplicate line in reject sample
            {
                "total_rows": 3,
                "counts": {"accepted": 1, "invalid": 2},
                "reconciled": True,
                "rejects": [
                    {"line": 2, "reason": "invalid"},
                    {"line": 2, "reason": "invalid"},
                ],
            },
        ]
        for bad in bad_summaries:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    build_safe_prompt_payload(bad)

    def test_golden_scenarios_deterministic_triage(self):
        mixed = {"accepted": 9993, "invalid": 4, "conflict": 2, "duplicate": 1}
        cases = [
            ({"accepted": 100}, True, "low", True),
            ({"accepted": 98, "invalid": 1, "duplicate": 1}, True, "low", True),
            (mixed, True, "medium", False),
            ({"accepted": 100}, False, "high", False),
        ]
        for counts, reconciled, expected_sev, expected_release in cases:
            summary = {
                "total_rows": sum(counts.values()),
                "counts": counts,
                "reconciled": reconciled,
            }
            with self.subTest(counts=counts, reconciled=reconciled):
                out = triage_batch_summary(summary)
                self.assertEqual(out["severity"], expected_sev)
                self.assertEqual(out["safe_to_release"], expected_release)

    def test_batch_with_no_accepted_rows_is_never_released(self):
        for counts in ({"accepted": 0}, {"accepted": 0, "invalid": 100}):
            with self.subTest(counts=counts):
                summary = {"total_rows": sum(counts.values()), "counts": counts, "reconciled": True}
                out = triage_batch_summary(summary)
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
            "null content envelope": {
                "return_value": io.BytesIO(json.dumps({"content": None}).encode("utf-8"))
            },
            "non-dict block": {
                "return_value": io.BytesIO(json.dumps({"content": ["bad"]}).encode("utf-8"))
            },
        }
        for name, behavior in failures.items():
            with self.subTest(name), patch("urllib.request.urlopen", **behavior):
                with self.assertLogs("src.ai_triage", level="WARNING"):
                    out = triage_batch_summary(self._clean_summary())
                self.assertEqual(out["severity"], "low")
                self.assertTrue(out["safe_to_release"])

    def test_rule_based_triage_is_held_to_the_same_safety_gate(self):
        approval = deterministic_triage(self._clean_summary())
        blocked = {**self._clean_summary(), "reconciled": False}
        with patch("src.ai_triage._apply_rules", return_value=approval):
            with self.assertRaises(ValueError):
                deterministic_triage(blocked)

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
        unsafe_answer = {
            "severity": "low",
            "safe_to_release": True,
            "root_cause_hypothesis": "Looks fine.",
            "recommended_action": "Ship it.",
        }
        with self.assertRaises(ValueError):
            triage_batch_summary(conflict_summary, llm_fn=lambda _: unsafe_answer)

        bad_schema_answer = {
            "severity": "critical_urgent",
            "safe_to_release": False,
            "root_cause_hypothesis": "Conflicts found.",
            "recommended_action": "Hold batch.",
        }
        with self.assertRaises(ValueError):
            triage_batch_summary(conflict_summary, llm_fn=lambda _: bad_schema_answer)

        extra_key_answer = {
            "severity": "medium",
            "safe_to_release": False,
            "root_cause_hypothesis": "Conflicts found.",
            "recommended_action": "Hold batch.",
            "extra_field": "unexpected",
        }
        with self.assertRaises(ValueError):
            triage_batch_summary(conflict_summary, llm_fn=lambda _: extra_key_answer)

        good_answer = {
            "severity": "medium",
            "safe_to_release": False,
            "root_cause_hypothesis": "Two rows share an ID with conflicting route codes.",
            "recommended_action": "Hold release and verify upstream ID 00000001.",
        }
        valid = triage_batch_summary(conflict_summary, llm_fn=lambda _: good_answer)
        self.assertEqual(valid["severity"], "medium")
        self.assertFalse(valid["safe_to_release"])

    def test_mutating_llm_callback_cannot_bypass_safety_gate(self):
        conflict_summary = {
            "total_rows": 3,
            "counts": {"accepted": 1, "conflict": 2},
            "reconciled": True,
            "rejects": [{"line": 2, "reason": "conflict"}, {"line": 3, "reason": "conflict"}],
        }

        def mutating_llm(payload):
            payload["counts"]["conflict"] = 0
            return {
                "severity": "low",
                "safe_to_release": True,
                "root_cause_hypothesis": "Tampered payload.",
                "recommended_action": "Ship it.",
            }

        with self.assertRaises(ValueError):
            triage_batch_summary(conflict_summary, llm_fn=mutating_llm)


if __name__ == "__main__":
    unittest.main()
