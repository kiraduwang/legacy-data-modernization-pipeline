"""Read-only Model Context Protocol (MCP) server over stdio (JSON-RPC 2.0).

Exposes two allowlisted synthetic-batch inspection tools with bounded frame reads,
strict JSON-RPC 2.0 validation, and no write or shell capabilities.
"""

import json
import sys
from contextlib import closing
from typing import Any, BinaryIO

from src.ai_triage import deterministic_triage
from src.migration import migrate, reconciles
from src.synthetic_batch import build_synthetic_cases, detect_faults

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "legacy-data-modernization-mcp", "version": "1.0.0"}
MAX_RPC_BYTES = 64 * 1024

# JSON-RPC 2.0 error codes
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602

READ_ONLY = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True}
NO_ARGUMENTS = {"type": "object", "properties": {}, "additionalProperties": False}

TOOLS = [
    {
        "name": "run_batch_audit",
        "description": (
            "Run the 10,000-row synthetic batch audit and return counts, "
            "reconciliation status, and read-only rule-based triage."
        ),
        "inputSchema": NO_ARGUMENTS,
        "annotations": READ_ONLY,
    },
    {
        "name": "check_reconciliation_faults",
        "description": (
            "Verify bidirectional SQL EXCEPT catches all 4 injected faults "
            "(deletion, mutated route, substituted ID, extra record)."
        ),
        "inputSchema": NO_ARGUMENTS,
        "annotations": READ_ONLY,
    },
]


def _run_batch_audit() -> dict[str, Any]:
    cases = build_synthetic_cases()
    db, counts, _ = migrate(cases)
    with closing(db):
        is_reconciled = reconciles(db)
    summary = {"total_rows": len(cases), "counts": counts, "reconciled": is_reconciled}
    return {**summary, "triage": deterministic_triage(summary)}


def _check_reconciliation_faults() -> dict[str, Any]:
    db, _, _ = migrate(build_synthetic_cases())
    with closing(db):
        results = detect_faults(db)
    return {"all_faults_caught": all(results.values()), "fault_checks": results}


def _result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _call_tool(req_id: Any, params: dict[str, Any]) -> dict[str, Any]:
    name = params.get("name")
    arguments = params.get("arguments", {})
    if not isinstance(arguments, dict) or arguments:
        return _error(req_id, INVALID_PARAMS, "Tool does not accept arguments")

    if name == "run_batch_audit":
        payload = _run_batch_audit()
    elif name == "check_reconciliation_faults":
        payload = _check_reconciliation_faults()
    else:
        return _error(req_id, INVALID_PARAMS, f"Unknown tool: {name}")
    content = [{"type": "text", "text": json.dumps(payload)}]
    return _result(req_id, {"content": content, "isError": False})


def handle_rpc_line(raw_line: str) -> dict[str, Any] | None:
    """Handle one JSON-RPC 2.0 line. Valid notifications (without an id) return None."""
    if len(raw_line.encode("utf-8")) > MAX_RPC_BYTES:
        return _error(None, INVALID_REQUEST, "Request exceeds size limit")
    try:
        req = json.loads(raw_line)
    except (ValueError, RecursionError):
        return _error(None, PARSE_ERROR, "Parse error")

    if (
        not isinstance(req, dict)
        or req.get("jsonrpc") != "2.0"
        or not isinstance(req.get("method"), str)
    ):
        return _error(None, INVALID_REQUEST, "Invalid request")
    if "id" not in req:
        return None

    req_id, method = req["id"], req["method"]
    if isinstance(req_id, bool) or not isinstance(req_id, (type(None), str, int, float)):
        return _error(None, INVALID_REQUEST, "Request id must be a string, number, or null")
    if "params" in req and req["params"] is not None:
        if not isinstance(req["params"], dict):
            return _error(req_id, INVALID_PARAMS, "params must be an object")
        params = req["params"]
    else:
        params = {}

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
        return _call_tool(req_id, params)
    return _error(req_id, METHOD_NOT_FOUND, f"Method not found: {method}")


def _read_bounded_line(stream: BinaryIO) -> tuple[bytes | None, bool]:
    """Read one newline-delimited frame without buffering more than MAX_RPC_BYTES."""
    chunk = stream.readline(MAX_RPC_BYTES + 1)
    if not chunk:
        return None, False
    if len(chunk) > MAX_RPC_BYTES and not chunk.endswith(b"\n"):
        # Discard the remainder of the oversized line in fixed chunks before reading next frame.
        while True:
            rest = stream.readline(MAX_RPC_BYTES)
            if not rest or rest.endswith(b"\n"):
                break
        return b"", True
    if len(chunk.rstrip(b"\r\n")) > MAX_RPC_BYTES:
        return b"", True
    return chunk, False


def main() -> None:
    stream = sys.stdin.buffer
    while True:
        raw, oversized = _read_bounded_line(stream)
        if raw is None:
            break
        if oversized:
            resp: dict[str, Any] | None = _error(None, INVALID_REQUEST, "Request exceeds size limit")
        else:
            try:
                line = raw.decode("utf-8").strip()
            except UnicodeDecodeError:
                resp = _error(None, PARSE_ERROR, "Invalid UTF-8")
            else:
                if not line:
                    continue
                resp = handle_rpc_line(line)
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
