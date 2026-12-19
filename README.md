# Legacy Data Modernization Pipeline

[![Verify Migration Pipeline](https://github.com/kiraduwang/legacy-data-modernization-pipeline/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/kiraduwang/legacy-data-modernization-pipeline/actions/workflows/ci.yml)

Many legacy enterprise and postal batch systems export nightly fixed-width text files. The files have no column headers and no commas, and a simple row count can miss corrupted data.

This proof-of-concept moves that workflow to **Python 3.12, SQLite, and AWS SAM**. It:
- validates every field and isolates bad or conflicting rows
- checks that the exported CSV matches the accepted rows with bidirectional `SQL EXCEPT`
- offers read-only AI triage and MCP tools for inspecting a batch

## 30-Second Local Demo (No AWS Account or Installs Needed)

Requires Python 3.12+ (standard library only):

```bash
python3 demo.py
```

Add `--open` to open the HTML Batch Audit Report (`reports/batch_audit_report.html`) in your browser. The top of the report looks like this:

![Batch audit report: 10,000 total rows, 9,993 accepted, 4 invalid, 2 conflict, 1 duplicate, and the 7 rejected source lines](docs/audit_report.png)

What the demo verifies:
1. Parses 10,000 synthetic 21-byte fixed-width rows (`9,993` accepted, `4` invalid, `2` conflict, `1` duplicate).
2. Reverses the input order to prove the exported CSV stays identical.
3. Injects 4 silent faults (deleted row, mutated route, swapped ID, extra row) and confirms `SQL EXCEPT` catches all four.
4. Replays the AWS Lambda S3 handler twice locally to verify idempotent output keys and SHA-256 input/output hashing.
5. Runs the read-only AI reject triage gate (PII-free payload, strict JSON schema, deterministic offline fallback) and writes the HTML audit report.

Run the core checks and the automated tests:

```bash
python3 verify_migration.py
python3 -m unittest discover -s tests -v
```

## Repository Layout

```text
legacy-data-modernization-pipeline/
├── demo.py                      # One-command local demo + HTML audit report
├── verify_migration.py          # Local checks: counts, reversed input, and 4 injected faults
├── template.yaml                # Hardened Free-Tier AWS SAM stack (S3 -> Lambda -> CloudWatch)
├── src/
│   ├── migration.py             # Core 21-byte parser, SQLite rules, and SQL EXCEPT check
│   ├── synthetic_batch.py       # 10,000-row test batch and fault injection
│   ├── lambda_handler.py        # AWS Lambda entry point (incoming/ -> processed/ & rejects/)
│   ├── ai_triage.py             # Read-only AI reject triage (PII-free, schema-gated, offline fallback)
│   └── mcp_server.py            # Hardened read-only MCP server over stdio (JSON-RPC 2.0)
├── scripts/
│   ├── local_s3.py              # In-memory S3 stand-in for the demo and tests
│   ├── generate_sample_batch.py # Writes a 10,000-row sample_batch.txt for live S3 uploads
│   ├── build_audit_report.py    # Builds reports/batch_audit_report.html
│   └── report_template.html    # Page layout for the audit report
├── tests/
│   ├── test_migration.py        # Core ETL, leap-day, order, and fault-injection tests
│   ├── test_lambda_handler.py   # Offline Lambda S3, idempotency, and anti-loop tests
│   ├── test_ai_triage_eval.py   # Eval gate for PII stripping, JSON schema, and release safety
│   ├── test_mcp_server.py       # Read-only MCP allowlist and RPC size-guard tests
│   ├── test_spec_contract.py    # Locks spec counts, title, and AWS Free-Tier rules
│   └── test_security_hygiene.py # Scans for leaked AWS keys/ARNs and verifies S3/Lambda hardening
└── docs/
    ├── SPEC.md                  # 21-byte file format, SQLite schema, and rejection rules
    ├── AI_SWE_WORKFLOW.md       # Deterministic data plane vs. bounded AI triage & MCP workflow
    ├── SECURITY_OPSEC.md        # AWS hardening controls and operator OpSec checklist
    ├── RUNBOOK.md               # AWS deploy, CloudWatch log check, and tear-down steps
    └── audit_report.png         # Screenshot of the HTML audit report shown above
```

## Input Format (21-Byte Fixed-Width ASCII)

Each line is 21 numeric ASCII digits (`\r\n` or `\n` line ending):

| Bytes | Field | Format | Example |
|---|---|---|---|
| `0..7` | `id` | 8-digit zero-padded string | `00000001` |
| `8..15` | `day` | `YYYYMMDD` (valid calendar date, including leap days) | `20240229` |
| `16..20` | `route` | 5-digit zero-padded route code | `00001` |

- `invalid`: bad length, non-ASCII bytes, non-digits, or impossible dates (like `2023-02-29`).
- `conflict`: same `id` with different dates or routes. Both rows are rejected instead of guessing.
- `duplicate`: exact repeated row. First copy is kept; extras are rejected.

## Where AI and MCP Fit (and Where They Do Not)

Core batch parsing, validation, and `SQL EXCEPT` reconciliation stay **100% deterministic** so an LLM can never corrupt or drop records. AI and agent tooling are strictly read-only:
- **AI Reject Triage (`src/ai_triage.py`):** Sees only aggregate counts and reject line numbers (zero raw records), enforces a strict JSON schema, and blocks any response that tries to approve release when rows conflict, reconciliation fails, or no rows were accepted. It calls the Anthropic API only when `ANTHROPIC_API_KEY` is set. Without a key, or if the call fails, it uses fixed rules.
- **Read-Only MCP Server (`src/mcp_server.py`):** Exposes two allowlisted JSON-RPC 2.0 inspection tools (`run_batch_audit` and `check_reconciliation_faults`) over stdio with zero write or shell access.

Start the MCP server from the repo root. An MCP client runs the same command and talks to it over stdin and stdout:

```bash
python3 -m src.mcp_server
```

To list its tools without a client:

```bash
echo '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' | python3 -m src.mcp_server
```

## AWS Deployment & Hardening (Free Tier)

`template.yaml` deploys an **S3 -> Lambda (Python 3.12) -> CloudWatch Logs** stack using AWS SAM.

| Risk / Failure Mode | Protection Built In |
|---|---|
| Duplicate S3 deliveries | Output keys use the first 16 hex characters of the input SHA-256 (`processed/<sha256-prefix>.csv`), so replays stay idempotent |
| Export does not match accepted rows | Bidirectional `SQL EXCEPT` runs before upload, logs input/output SHA-256 hashes, and fails loud on mismatch |
| S3-to-Lambda infinite loops | Trigger listens only to `incoming/`; Lambda blocks non-`incoming/` keys and `..` paths; outputs write to `processed/` and `rejects/` |
| Ephemeral Lambda `/tmp` limits | In-memory SQLite (`:memory:`) with a 10 MB input cap and no persistent local disk state |
| Partial writes | Full parse, reject, and reconciliation finish in memory before any S3 upload |
| Storage & transport security | S3 enforces SSE-S3 (`AES256`), blocks all public access, denies non-TLS traffic, and scopes IAM strictly to `incoming/*`, `processed/*`, and `rejects/*` |

Deploy and run a live 10,000-row upload (read `docs/SECURITY_OPSEC.md` and `docs/RUNBOOK.md` first):

```bash
sam validate --lint
sam build
sam deploy --guided --profile usps-demo  # Stack Name: legacy-data-pipeline (all lowercase)
python3 -m scripts.generate_sample_batch
aws s3 cp sample_batch.txt s3://<BucketName>/incoming/sample_batch.txt --profile usps-demo
```
