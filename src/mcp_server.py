"""Hardened, read-only Model Context Protocol (MCP) server over stdio (JSON-RPC 2.0).

Security & OpSec controls:
- Strict tool allowlist: exposes ONLY read-only operational audit tools (zero writes, zero shell).
- Zero raw records, secrets, or AWS credentials returned in tool responses.
- Enforces MAX_RPC_BYTES frame limit and strict JSON-RPC method validation.
"""

import json
import sys
from typing import Any

from src.ai_triage import deterministic_triage
from verify_migration import build_synthetic_cases, migrate, reconciles

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "legacy-data-modernization-mcp", "version": "1.0.0"}
MAX_RPC_BYTES = 64 * 1024

# JSON-RPC 2.0 error codes
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602

TOOLS = [
    {
        "name": "run_batch_audit",
        "description": "Run the 10,000-row synthetic batch audit and return counts, reconciliation status, and read-only triage.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "check_reconciliation_faults",
        "description": "Verify bidirectional SQL EXCEPT catches all 4 injected faults (deletion, mutated route, swapped ID, extra row).",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    },
]


def _run_batch_audit() -> dict[str, Any]:
    cases = build_synthetic_cases()
    db, counts, _ = migrate(cases)
    is_reconciled = reconciles(db)
    db.close()
    summary = {"total_rows": len(cases), "counts": counts, "reconciled": is_reconciled, "rejects": []}
    return {
        "total_rows": len(cases),
        "counts": counts,
        "reconciled": is_reconciled,
        "triage": deterministic_triage(summary),
    }


def _check_reconciliation_faults() -> dict[str, Any]:
    db, _, _ = migrate(build_synthetic_cases())
    faults = {
        "deletion": "DELETE FROM exported WHERE id='00000000'",
        "mutated_route": "UPDATE exported SET route='55555' WHERE id='00000000'",
        "substituted_id": "UPDATE exported SET id='99999999' WHERE id='00000000'",
        "extra_record": "INSERT INTO exported VALUES('88888888','2024-02-29','00001')",
    }
    results = {}
    for label, sql in faults.items():
        db.execute("SAVEPOINT fault")
        db.execute(sql)
        results[label] = not reconciles(db)
        db.execute("ROLLBACK TO fault")
        db.execute("RELEASE fault")
    db.close()
    return {"all_faults_caught": all(results.values()), "fault_checks": results}


def _result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _call_tool(req_id: Any, name: Any) -> dict[str, Any]:
    if name == "run_batch_audit":
        payload = _run_batch_audit()
    elif name == "check_reconciliation_faults":
        payload = _check_reconciliation_faults()
    else:
        return _error(req_id, INVALID_PARAMS, f"Unknown tool: {name}")
    content = [{"type": "text", "text": json.dumps(payload)}]
    return _result(req_id, {"content": content, "isError": False})


def handle_rpc_line(raw_line: str) -> dict[str, Any] | None:
    """Handle one JSON-RPC 2.0 line. Notifications (requests without an id) return None."""
    if len(raw_line.encode("utf-8")) > MAX_RPC_BYTES:
        return _error(None, INVALID_REQUEST, "Request exceeds size limit")
    try:
        req = json.loads(raw_line)
    except (json.JSONDecodeError, RecursionError):
        return _error(None, PARSE_ERROR, "Parse error")

    if not isinstance(req, dict) or not isinstance(req.get("method"), str):
        return _error(None, INVALID_REQUEST, "Invalid request")
    if "id" not in req:
        return None

    req_id, method = req["id"], req["method"]
    params = req.get("params") or {}
    if not isinstance(params, dict):
        return _error(req_id, INVALID_PARAMS, "params must be an object")

    if method == "initialize":
        return _result(
            req_id,
            {
                "protocolVersion": PROTOCOL_VERSION,
                "serverInfo": SERVER_INFO,
                "capabilities": {"tools": {}},
            },
        )
    if method == "ping":
        return _result(req_id, {})
    if method == "tools/list":
        return _result(req_id, {"tools": TOOLS})
    if method == "tools/call":
        return _call_tool(req_id, params.get("name"))
    return _error(req_id, METHOD_NOT_FOUND, f"Method not found: {method}")


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        resp = handle_rpc_line(line)
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
