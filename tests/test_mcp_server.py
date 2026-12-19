"""Tests for the hardened, read-only MCP server (JSON-RPC 2.0 over stdio)."""

import json
import subprocess
import sys
import unittest
from pathlib import Path

from src.mcp_server import MAX_RPC_BYTES, handle_rpc_line

ROOT = Path(__file__).resolve().parent.parent


def rpc(method, params=None):
    request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    return handle_rpc_line(json.dumps(request))


def call_tool(name):
    return json.loads(rpc("tools/call", {"name": name})["result"]["content"][0]["text"])


class TestMCPServer(unittest.TestCase):
    def test_initialize_and_list_tools_are_read_only(self):
        server_info = rpc("initialize")["result"]["serverInfo"]
        self.assertEqual(server_info["name"], "legacy-data-modernization-mcp")

        tools = rpc("tools/list")["result"]["tools"]
        names = {tool["name"] for tool in tools}
        self.assertEqual(names, {"run_batch_audit", "check_reconciliation_faults"})
        for tool in tools:
            self.assertTrue(tool["annotations"]["readOnlyHint"])
            self.assertFalse(tool["annotations"]["destructiveHint"])

    def test_call_batch_audit_and_fault_checks(self):
        audit = call_tool("run_batch_audit")
        self.assertEqual(
            audit["counts"],
            {"invalid": 4, "conflict": 2, "duplicate": 1, "accepted": 9993},
        )
        self.assertTrue(audit["reconciled"])
        self.assertFalse(audit["triage"]["safe_to_release"])

        faults = call_tool("check_reconciliation_faults")
        self.assertTrue(faults["all_faults_caught"])
        self.assertEqual(len(faults["fault_checks"]), 4)

    def test_blocks_unknown_tools_methods_and_oversized_frames(self):
        self.assertEqual(rpc("tools/call", {"name": "delete_bucket"})["error"]["code"], -32602)
        self.assertEqual(rpc("shell/exec")["error"]["code"], -32601)
        oversized = handle_rpc_line("x" * (MAX_RPC_BYTES + 10))
        self.assertEqual(oversized["error"]["code"], -32600)

    def test_malformed_requests_return_errors_instead_of_crashing(self):
        cases = {
            "{": -32700,
            "[" * 60_000: -32700,
            "[]": -32600,
            "5": -32600,
            "{}": -32600,
            '{"id": 1, "method": "tools/call", "params": [1]}': -32602,
        }
        for line, code in cases.items():
            with self.subTest(line=line[:60]):
                self.assertEqual(handle_rpc_line(line)["error"]["code"], code)

    def test_ping_is_answered_and_notifications_are_not(self):
        self.assertEqual(handle_rpc_line('{"id": 1, "method": "ping"}')["result"], {})
        for method in ("notifications/initialized", "notifications/cancelled"):
            self.assertIsNone(handle_rpc_line(json.dumps({"method": method})))

    def test_documented_command_answers_over_stdio(self):
        proc = subprocess.run(
            [sys.executable, "-m", "src.mcp_server"],
            input='[]\n\n{"id": 7, "method": "ping"}\n',
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        replies = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual([reply["id"] for reply in replies], [None, 7])


if __name__ == "__main__":
    unittest.main()
