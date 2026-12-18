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


def handle_rpc_line(raw_line: str) -> dict[str, Any] | None:
    """Handle one JSON-RPC 2.0 request line and return a response dict (or None for notifications)."""
    if len(raw_line.encode("utf-8")) > MAX_RPC_BYTES:
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Request exceeds size limit"}}
    try:
        req = json.loads(raw_line)
    except json.JSONDecodeError:
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}

    req_id = req.get("id")
    method = req.get("method")
    params = req.get("params") or {}

    if method == "notifications/initialized":
        return None
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "serverInfo": SERVER_INFO,
                "capabilities": {"tools": {}},
            },
        }
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        name = params.get("name")
        if name == "run_batch_audit":
            payload = _run_batch_audit()
        elif name == "check_reconciliation_faults":
            payload = _check_reconciliation_faults()
        else:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": f"Unknown tool: {name}"}}
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"content": [{"type": "text", "text": json.dumps(payload)}], "isError": False},
        }

    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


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
