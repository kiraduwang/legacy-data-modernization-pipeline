"""Tests for the hardened, read-only MCP server (JSON-RPC 2.0 over stdio)."""

import json
import unittest

from src.mcp_server import MAX_RPC_BYTES, handle_rpc_line


class TestMCPServer(unittest.TestCase):
    def test_initialize_and_list_tools_are_read_only(self):
        init = handle_rpc_line(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}))
        self.assertEqual(init["result"]["serverInfo"]["name"], "legacy-data-modernization-mcp")

        listed = handle_rpc_line(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}))
        tools = listed["result"]["tools"]
        self.assertEqual({t["name"] for t in tools}, {"run_batch_audit", "check_reconciliation_faults"})
        for tool in tools:
            self.assertTrue(tool["annotations"]["readOnlyHint"])
            self.assertFalse(tool["annotations"]["destructiveHint"])

    def test_call_batch_audit_and_fault_checks(self):
        audit_resp = handle_rpc_line(
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "run_batch_audit"}})
        )
        audit = json.loads(audit_resp["result"]["content"][0]["text"])
        self.assertEqual(audit["counts"], {"invalid": 4, "conflict": 2, "duplicate": 1, "accepted": 9993})
        self.assertTrue(audit["reconciled"])
        self.assertFalse(audit["triage"]["safe_to_release"])

        fault_resp = handle_rpc_line(
            json.dumps(
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "check_reconciliation_faults"}}
            )
        )
        faults = json.loads(fault_resp["result"]["content"][0]["text"])
        self.assertTrue(faults["all_faults_caught"])
        self.assertEqual(len(faults["fault_checks"]), 4)

    def test_blocks_unknown_tools_methods_and_oversized_frames(self):
        bad_tool = handle_rpc_line(
            json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "delete_bucket"}})
        )
        self.assertEqual(bad_tool["error"]["code"], -32602)

        bad_method = handle_rpc_line(json.dumps({"jsonrpc": "2.0", "id": 6, "method": "shell/exec"}))
        self.assertEqual(bad_method["error"]["code"], -32601)

        huge = handle_rpc_line("x" * (MAX_RPC_BYTES + 10))
        self.assertEqual(huge["error"]["code"], -32600)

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


if __name__ == "__main__":
    unittest.main()
