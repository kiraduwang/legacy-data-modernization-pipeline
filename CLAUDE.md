# CLAUDE.md - Master Guardrails & Project Contract

## Project Purpose & Framing
This repo (`legacy-data-modernization-pipeline`) is a **proof-of-concept shadow-run migration pipeline** backing Kevin C.'s USPS IT Computer Analyst/Programmer Associate application.
- **What it models:** Modernizing legacy enterprise/postal fixed-width ASCII batch files (similar to mainframe/Mail.dat flat-file feeds) into validated relational SQL + serverless AWS (S3 -> Lambda -> CloudWatch) with read-only AI/MCP observability.
- **Honest framing:** Never claim USPS runs Python everywhere or claim AWS RDS/production mainframe connections exist here. Keep the framing accurate: a clean, verified Python 3.12 + SQLite + AWS SAM proof-of-concept.

## DO NOT TOUCH (Locked Contracts Enforced by CI)
Never rename, weaken, or alter any of the following:
1. **README H1 Title (Line 1):** `# Legacy Data Modernization Pipeline`
2. **21-Byte Fixed-Width Spec:** `id` (8 digits), `day` (`YYYYMMDD`, leap-day validated), `route` (5 digits).
3. **Exact Synthetic Verification Counts (`verify_migration.py`):**
   - `10000` total rows: `accepted: 9993`, `invalid: 4`, `conflict: 2`, `duplicate: 1`
   - Must keep reversed-input determinism and all 4 fault-injection checks (`DELETE`, mutated `route`, substituted `id`, `INSERT`) caught by bidirectional `SQL EXCEPT`.
4. **Deterministic Data Plane vs. Read-Only AI/MCP Plane:**
   - NEVER put an LLM in `src/migration.py`, `verify_migration.py`, or `src/lambda_handler.py`.
   - Keep `src/ai_triage.py` strictly read-only, PII-free (zero raw records/bucket names in LLM payload), schema-validated, with `safe_to_release` blocked whenever `reconciled=False` or `conflict > 0`.
   - Keep `src/mcp_server.py` strictly read-only (only `run_batch_audit` and `check_reconciliation_faults`, zero write/shell tools, 64 KB RPC cap).
5. **AWS Free-Tier & Hardening (`template.yaml` + `src/lambda_handler.py`):**
   - Keep SSE-S3 (`AES256`), `DenyInsecureTransport` (`aws:SecureTransport: false`), all 4 Block Public Access flags, least-privilege IAM (`incoming/*`, `processed/*`, `rejects/*`), 14-day CloudWatch retention, `MAX_INPUT_BYTES` (10 MB), and `validate_incoming_key()`.
   - NEVER add paid always-on AWS resources (`AWS::RDS::DBInstance`, `AWS::EC2::NatGateway`, etc.).
   - Keep Python 3.12+ standard library only (zero third-party `pip` dependencies).

## Code Craft & Anti-Slop Standards
- **Lean, human-first code (YAGNI):** Zero speculative abstractions, wrapper classes, unused helpers, dead imports, or boilerplate.
- **Single responsibility & shallow flow:** Short functions with guard clauses and early raises instead of nested `if/else` blocks.
- **Self-documenting names over noisy comments:** Use clear names and type hints; comment only *why* a non-obvious rule exists.
- **Clean root topology:** Only `README.md`, `CLAUDE.md`, `LICENSE`, `requirements.txt`, `demo.py`, `verify_migration.py`, `template.yaml`, and `.gitignore` belong at the root.
- **Plain, human README prose:** Short sentences, concrete commands, zero AI-isms (no "leveraging", "robust", "seamless", "comprehensive", "pivotal", or em-dashes).

## Strict AWS OpSec Rules
- NEVER ask the user to paste AWS passwords, root credentials, IAM keys, or API keys into chat.
- NEVER print or commit `~/.aws/credentials`, `samconfig.toml`, environment secrets, or unredacted 12-digit AWS Account IDs.
- Always instruct the user to configure a dedicated IAM deployer profile (`--profile usps-demo`) themselves and set a $1 AWS Budgets alert before deploying.
- Always use an all-lowercase SAM stack name (e.g., `legacy-data-pipeline`) so the generated S3 bucket name is valid.
- Always redact any 12-digit AWS Account ID to `<ACCOUNT_ID>` before adding live CloudWatch output to `README.md`.
- NEVER add a full personal name or job posting number to this file (`Kevin C.` is the only allowed form).
- NEVER add `Co-Authored-By`, `Claude-Session`, or any other AI attribution lines to commits or pull requests.

## Required Checks Before Any Commit
All three must exit 0:
```bash
python3 demo.py
python3 verify_migration.py
python3 -m unittest discover -s tests -v
```
