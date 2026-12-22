"""Read-only batch triage with validated response fields and rule-based fallback.

Inputs are restricted to aggregate counts and reject line metadata (no raw records or
bucket names). Outputs are checked against fixed keys and release-safety rules.
"""

import copy
import json
import logging
import os
import urllib.request
from http.client import HTTPException
from typing import Any, Callable

logger = logging.getLogger(__name__)

ALLOWED_SEVERITIES = ("low", "medium", "high")
ALLOWED_COUNT_KEYS = ("accepted", "invalid", "conflict", "duplicate")
ALLOWED_REJECT_REASONS = ("invalid", "conflict", "duplicate")
REQUIRED_KEYS = {"severity", "safe_to_release", "root_cause_hypothesis", "recommended_action"}
MAX_TEXT_LENGTH = 500


def _non_negative_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a non-negative integer")
    return value


def _validated_counts(raw_counts: Any) -> dict[str, int]:
    if not isinstance(raw_counts, dict):
        raise ValueError("counts must be a mapping")
    cleaned: dict[str, int] = {}
    for key, value in raw_counts.items():
        if key not in ALLOWED_COUNT_KEYS:
            raise ValueError(f"Unsupported count key: {key}")
        cleaned[key] = _non_negative_int(value, f"counts[{key}]")
    return cleaned


def build_safe_prompt_payload(summary: dict[str, Any]) -> dict[str, Any]:
    """Return a minimal payload containing only allowlisted counts and reject metadata."""
    if not isinstance(summary, dict):
        raise ValueError("summary must be a mapping")
    reconciled = summary.get("reconciled")
    if not isinstance(reconciled, bool):
        raise ValueError("reconciled must be a boolean")

    counts = _validated_counts(summary.get("counts"))
    total_rows = _non_negative_int(summary.get("total_rows"), "total_rows")
    if sum(counts.values()) != total_rows:
        raise ValueError("counts must sum to total_rows")

    reject_sample = []
    seen_lines: set[int] = set()
    sample_reason_counts = {reason: 0 for reason in ALLOWED_REJECT_REASONS}
    raw_rejects = summary.get("rejects", [])
    if not isinstance(raw_rejects, list):
        raise ValueError("rejects must be a list")
    for item in raw_rejects[:20]:
        if not isinstance(item, dict):
            raise ValueError("each reject entry must be a mapping")
        reason = item.get("reason")
        if reason not in ALLOWED_REJECT_REASONS:
            raise ValueError(f"Unsupported reject reason: {reason}")
        line = _non_negative_int(item.get("line"), "line")
        if line < 1 or line > total_rows:
            raise ValueError(f"Reject line {line} is outside 1..{total_rows}")
        if line in seen_lines:
            raise ValueError(f"Duplicate reject sample line: {line}")
        seen_lines.add(line)
        sample_reason_counts[reason] += 1
        if sample_reason_counts[reason] > counts.get(reason, 0):
            raise ValueError(f"Reject sample count exceeds counts[{reason}]")
        reject_sample.append({"line": line, "reason": reason})

    return {
        "total_rows": total_rows,
        "counts": counts,
        "reconciled": reconciled,
        "reject_sample": reject_sample,
    }


def is_release_blocked(summary: dict[str, Any]) -> bool:
    """Block release unless reconciled is True, conflicts are zero, and accepted > 0."""
    if not isinstance(summary, dict) or summary.get("reconciled") is not True:
        return True
    counts = _validated_counts(summary.get("counts", {}))
    has_conflicts = counts.get("conflict", 0) > 0
    has_accepted_rows = counts.get("accepted", 0) > 0
    return has_conflicts or not has_accepted_rows


def validate_triage_output(result: dict[str, Any], summary: dict[str, Any]) -> dict[str, Any]:
    """Verify exact response fields, value bounds, and release-safety invariants."""
    if not isinstance(result, dict) or set(result.keys()) != REQUIRED_KEYS:
        raise ValueError(f"Triage response must contain exact keys: {sorted(REQUIRED_KEYS)}")
    if result["severity"] not in ALLOWED_SEVERITIES:
        raise ValueError(f"Invalid severity: {result['severity']}")
    if not isinstance(result["safe_to_release"], bool):
        raise ValueError("safe_to_release must be a boolean")

    cleaned_text: dict[str, str] = {}
    for field in ("root_cause_hypothesis", "recommended_action"):
        value = result[field]
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > MAX_TEXT_LENGTH:
            raise ValueError(f"{field} must be a non-empty string up to {MAX_TEXT_LENGTH} chars")
        cleaned_text[field] = value.strip()

    if result["safe_to_release"] and is_release_blocked(summary):
        raise ValueError("Safety violation: safe_to_release is True for a blocked batch")

    return {
        "severity": result["severity"],
        "safe_to_release": result["safe_to_release"],
        **cleaned_text,
    }


def _triage(severity: str, safe_to_release: bool, cause: str, action: str) -> dict[str, Any]:
    return {
        "severity": severity,
        "safe_to_release": safe_to_release,
        "root_cause_hypothesis": cause,
        "recommended_action": action,
    }


def _apply_rules(summary: dict[str, Any]) -> dict[str, Any]:
    counts = _validated_counts(summary.get("counts", {}))
    accepted, conflicts, invalid, duplicates = (
        counts.get(name, 0) for name in ("accepted", "conflict", "invalid", "duplicate")
    )

    if summary.get("reconciled") is not True:
        return _triage(
            "high",
            False,
            "Post-export SQL EXCEPT mismatch detected between accepted and exported tables.",
            "Hold release, inspect logs, and investigate the batch before releasing.",
        )
    if conflicts > 0:
        return _triage(
            "medium",
            False,
            f"{conflicts} conflicting rows share an ID with mismatched dates or routes.",
            "Review the rejects summary with the upstream owner to resolve conflicting IDs.",
        )
    if accepted == 0:
        return _triage(
            "high",
            False,
            "No rows were accepted. The file is empty or does not match the 21-byte format.",
            "Hold release and ask the upstream owner to resend the batch.",
        )
    if invalid > 0 or duplicates > 0:
        return _triage(
            "low",
            True,
            f"Isolated {invalid} invalid and {duplicates} duplicate rows; the rest reconciled.",
            "Release processed CSV and notify upstream team of the rejected source lines.",
        )
    return _triage(
        "low",
        True,
        "All rows parsed cleanly with zero rejects and full SQL EXCEPT reconciliation.",
        "Proceed with downstream load.",
    )


def deterministic_triage(summary: dict[str, Any]) -> dict[str, Any]:
    """Rule-based offline triage held to the same output and safety validator."""
    safe_summary = build_safe_prompt_payload(summary)
    return validate_triage_output(_apply_rules(safe_summary), safe_summary)


def _extract_response_text(data: Any) -> str:
    """Extract the first text block from an Anthropic Messages API response envelope."""
    if not isinstance(data, dict) or not isinstance(data.get("content"), list):
        raise ValueError("Malformed API response envelope")
    for block in data["content"]:
        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
            return block["text"]
    raise ValueError(f"No text block in triage response (stop_reason={data.get('stop_reason')})")


def _call_anthropic_api(safe_payload: dict[str, Any], api_key: str, model: str) -> dict[str, Any]:
    """Call Anthropic Messages API using Python stdlib urllib only."""
    body = json.dumps(
        {
            "model": model,
            "max_tokens": 4000,
            "output_config": {"effort": "low"},
            "system": (
                "You are a batch ETL operations triage assistant. Return ONLY valid JSON with "
                "keys: severity (low|medium|high), safe_to_release (boolean), "
                "root_cause_hypothesis (string), recommended_action (string). Never set "
                "safe_to_release to true if reconciled is false, conflict count > 0, or "
                "accepted count is 0."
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
    return json.loads(_extract_response_text(data).strip())


def triage_batch_summary(
    summary: dict[str, Any],
    llm_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    model: str = "claude-opus-5-5",
) -> dict[str, Any]:
    """Run read-only triage via injected/live LLM when configured, else offline rules."""
    safe_payload = build_safe_prompt_payload(summary)
    if llm_fn is not None:
        raw = llm_fn(copy.deepcopy(safe_payload))
        return validate_triage_output(raw, safe_payload)

    api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        return deterministic_triage(safe_payload)

    try:
        raw = _call_anthropic_api(safe_payload, api_key=api_key, model=model)
        return validate_triage_output(raw, safe_payload)
    except (OSError, HTTPException, ValueError, KeyError, TypeError) as error:
        logger.warning("AI triage failed (%s). Using rule-based triage.", type(error).__name__)
        return deterministic_triage(safe_payload)
