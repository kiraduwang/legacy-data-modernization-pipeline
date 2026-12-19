# AI-Assisted SWE Workflow & Runtime Guardrails

This project uses AI in two deliberate, bounded ways without putting an LLM in charge of deterministic data integrity:

## 1. Runtime Boundary (Data Plane vs. AI Triage Plane)
- **Deterministic data plane (`src/migration.py`, `src/lambda_handler.py`):** Parsing 21-byte fixed-width records, leap-day validation, conflict/duplicate isolation, and bidirectional `SQL EXCEPT` reconciliation are 100% deterministic Python and SQL. No LLM ever touches raw records or `processed/*.csv`.
- **Read-only AI triage plane (`src/ai_triage.py`):** Runs *after* reconciliation on aggregate counts and reject line numbers only (zero raw records or bucket names leave the boundary). Responses must pass strict JSON schema validation and hard safety invariants (an LLM can never mark `safe_to_release: true` if `reconciled` is `false`, `conflict > 0`, or no rows were accepted). Without an API key, or if the API call fails, it uses deterministic rules.

## 2. AI-Assisted SDLC (Spec -> Contract Tests -> Eval Gate -> Human Approval)
- **Spec first (`docs/SPEC.md`):** Data layout and reconciliation rules are written down before code changes.
- **Agent guardrails (`CLAUDE.md`):** Locks spec counts, anti-slop code rules, repo layout, and AWS OpSec boundaries for AI coding assistants.
- **Automated CI gates (`tests/` + GitHub Actions):**
  - `test_migration.py` & `test_lambda_handler.py`: verify core ETL and S3/Lambda idempotency.
  - `test_ai_triage_eval.py`: golden eval suite blocking PII leaks, malformed JSON, or unsafe release recommendations.
  - `test_spec_contract.py`: blocks silent drift from documented specs or Free-Tier limits.
  - `test_security_hygiene.py`: blocks leaked AWS keys/ARNs and verifies S3 encryption, TLS-only policy, and input guards.
- **Human-in-the-loop cloud ops:** Every AWS credential setup, deployment, and teardown requires explicit human execution or per-command approval.
