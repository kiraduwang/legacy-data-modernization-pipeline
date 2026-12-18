"""Read-only AI reject triage with strict JSON schema validation and deterministic fallback.

Design boundary:
- Core ETL and SQL EXCEPT reconciliation stay 100% deterministic.
- This module is strictly read-only and NEVER mutates processed data.
- Outbound LLM payloads include ONLY aggregate counts and reject line metadata (zero raw records/PII).
- Calls the Anthropic Messages API via stdlib urllib only when ANTHROPIC_API_KEY is explicitly set.
"""

import json
import logging
import os
import urllib.request
from http.client import HTTPException
from typing import Any, Callable

logger = logging.getLogger(__name__)

ALLOWED_SEVERITIES = ("low", "medium", "high")
REQUIRED_KEYS = {"severity", "safe_to_release", "root_cause_hypothesis", "recommended_action"}


def build_safe_prompt_payload(summary: dict[str, Any]) -> dict[str, Any]:
    """Strip everything except non-sensitive batch metrics and reject reason metadata."""
    return {
        "total_rows": int(summary["total_rows"]),
        "counts": dict(summary["counts"]),
        "reconciled": bool(summary["reconciled"]),
        "reject_sample": [
            {"line": int(r["line"]), "reason": str(r["reason"])}
            for r in summary.get("rejects", [])[:20]
        ],
    }


def is_release_blocked(summary: dict[str, Any]) -> bool:
    """Block release on a failed reconciliation, any conflict, or an empty accepted set."""
    counts = summary.get("counts", {})
    has_conflicts = int(counts.get("conflict", 0)) > 0
    has_accepted_rows = int(counts.get("accepted", 0)) > 0
    return not summary.get("reconciled", False) or has_conflicts or not has_accepted_rows


def validate_triage_output(result: dict[str, Any], summary: dict[str, Any]) -> dict[str, Any]:
    """Enforce strict JSON schema and hard safety invariants on any triage response."""
    if not isinstance(result, dict) or not REQUIRED_KEYS.issubset(result.keys()):
        raise ValueError(f"Triage response missing required keys: {REQUIRED_KEYS}")
    if result["severity"] not in ALLOWED_SEVERITIES:
        raise ValueError(f"Invalid severity: {result['severity']}")
    if not isinstance(result["safe_to_release"], bool):
        raise ValueError("safe_to_release must be a boolean")
    if not isinstance(result["root_cause_hypothesis"], str) or not result["root_cause_hypothesis"].strip():
        raise ValueError("root_cause_hypothesis must be a non-empty string")
    if not isinstance(result["recommended_action"], str) or not result["recommended_action"].strip():
        raise ValueError("recommended_action must be a non-empty string")

    if result["safe_to_release"] and is_release_blocked(summary):
        raise ValueError("Safety violation: safe_to_release is True for a blocked batch")

    return {
        "severity": result["severity"],
        "safe_to_release": result["safe_to_release"],
        "root_cause_hypothesis": result["root_cause_hypothesis"].strip(),
        "recommended_action": result["recommended_action"].strip(),
    }


def deterministic_triage(summary: dict[str, Any]) -> dict[str, Any]:
    """Offline rule-based triage used when no API key is configured or as a fallback."""
    counts = summary.get("counts", {})
    reconciled = bool(summary.get("reconciled", False))
    conflicts = int(counts.get("conflict", 0))
    invalid = int(counts.get("invalid", 0))
    duplicates = int(counts.get("duplicate", 0))

    if not reconciled:
        out = {
            "severity": "high",
            "safe_to_release": False,
            "root_cause_hypothesis": "Post-export SQL EXCEPT mismatch detected between accepted and exported tables.",
            "recommended_action": "Hold release, inspect CloudWatch logs, and replay batch locally with verify_migration.py.",
        }
    elif conflicts > 0:
        out = {
            "severity": "medium",
            "safe_to_release": False,
            "root_cause_hypothesis": f"{conflicts} conflicting rows share an ID with mismatched dates or routes.",
            "recommended_action": "Review rejects summary with upstream owner to resolve conflicting IDs before release.",
        }
    elif int(counts.get("accepted", 0)) == 0:
        out = {
            "severity": "high",
            "safe_to_release": False,
            "root_cause_hypothesis": "No rows were accepted. The file is empty or not in the 21-byte format.",
            "recommended_action": "Hold release and ask the upstream owner to resend the batch.",
        }
    elif invalid > 0 or duplicates > 0:
        out = {
            "severity": "low",
            "safe_to_release": True,
            "root_cause_hypothesis": f"Isolated {invalid} invalid and {duplicates} duplicate rows; accepted set reconciled cleanly.",
            "recommended_action": "Release processed CSV and notify upstream team of malformed or repeated source lines.",
        }
    else:
        out = {
            "severity": "low",
            "safe_to_release": True,
            "root_cause_hypothesis": "All rows parsed cleanly with zero rejects and full SQL EXCEPT reconciliation.",
            "recommended_action": "Proceed with downstream load.",
        }
    return validate_triage_output(out, summary)


def _call_anthropic_api(safe_payload: dict[str, Any], api_key: str, model: str) -> dict[str, Any]:
    """Call Anthropic Messages API using Python stdlib only."""
    body = json.dumps(
        {
            "model": model,
            "max_tokens": 4000,
            "output_config": {"effort": "low"},
            "system": (
                "You are a batch ETL operations triage assistant. Return ONLY valid JSON with keys: "
                "severity (low|medium|high), safe_to_release (boolean), root_cause_hypothesis (string), "
                "recommended_action (string). Never set safe_to_release to true if reconciled is false, "
                "conflict count > 0, or accepted count is 0."
            ),
            "messages": [{"role": "user", "content": json.dumps(safe_payload)}],
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages",
        data=body,
        headers={
            "x-api-key": api_key,
            "anthropic-version": "2026-10-21",
            "content-type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    # Current models return thinking blocks before the text answer, so pick the text block by type.
    text = next((block["text"] for block in data["content"] if block["type"] == "text"), None)
    if text is None:
        raise ValueError(f"No text in triage response (stop_reason={data.get('stop_reason')})")
    return json.loads(text.strip())


def triage_batch_summary(
    summary: dict[str, Any],
    llm_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    model: str = "claude-opus-5-5",
) -> dict[str, Any]:
    """Run read-only triage via injected/live LLM if configured, else deterministic fallback."""
    safe_payload = build_safe_prompt_payload(summary)
    if llm_fn is not None:
        raw = llm_fn(safe_payload)
        return validate_triage_output(raw, summary)

    api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        return deterministic_triage(summary)

    try:
        raw = _call_anthropic_api(safe_payload, api_key=api_key, model=model)
        return validate_triage_output(raw, summary)
    except (OSError, HTTPException, ValueError, KeyError) as error:
        logger.warning("AI triage failed (%s). Using rule-based triage.", type(error).__name__)
        return deterministic_triage(summary)
