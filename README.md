# Legacy Data Modernization Pipeline

[![Verify Migration Pipeline](https://github.com/kiraduwang/legacy-data-modernization-pipeline/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/kiraduwang/legacy-data-modernization-pipeline/actions/workflows/ci.yml)

A fixed-width file can contain 10,000 records and still produce an incorrect export. A changed route or substituted ID can leave the row count unchanged.

This Python and SQLite proof of concept converts fixed-width records to CSV, isolates rejected rows, and verifies that every exported record matches the accepted data.

**10,000 synthetic records · 9,993 accepted · 7 rejected · 4 export faults detected**

## Run locally

Requires Python 3.12+ and its standard library. No AWS account or package installation is required.

```bash
python3 demo.py --open
```

`demo.py` runs offline by default (using rule-based triage), verifies the 10,000-row batch, simulates an S3-triggered Lambda upload and replay, and writes the HTML audit report (`reports/batch_audit_report.html`). Add `--open` to launch the report in your browser, or `--live-ai` to opt into the Anthropic API when `ANTHROPIC_API_KEY` is set.

Run standalone verification and all automated tests:

```bash
python3 verify_migration.py
python3 -m unittest discover -s tests -v
```

## How it works

```text
21-byte fixed-width records
            |
            v
   Parse and validate
            |
            v
     SQLite staging
        /       \
       v         v
   Accepted    Rejected
       |       Line + reason
       v
   CSV export
       |
       v
   Reload CSV into SQLite
       |
       v
   Compare accepted and exported rows in both directions
```

The export passes only when both `SQL EXCEPT` queries return zero rows. That catches missing records, unexpected records, and changed values.

## One record, end to end

```text
Input     000000022024022900002

ID        00000002        (bytes 0..7, 8 digits)
Date      2024-02-29      (bytes 8..15, YYYYMMDD calendar date)
Route     00002           (bytes 16..20, 5 digits)

CSV       00000002,2024-02-29,00002
```

IDs and routes stay text so leading zeros survive the migration.

## Why row counts are not enough

`verify_migration.py` injects four silent faults into the reloaded `exported` table and confirms bidirectional `SQL EXCEPT` catches every one:

| Injected fault | Row count changes? | Reconciliation detects it? |
|---|:---:|:---:|
| Deleted record | Yes | Yes |
| Changed route | **No** | **Yes** |
| Substituted ID | **No** | **Yes** |
| Extra record | Yes | Yes |

## Batch audit report

The audit report separates **export integrity** (the exported CSV matches all 9,993 accepted rows) from the **release recommendation** (hold release until the two conflicting source rows are resolved):

![Batch audit report showing PASS — 9,993 rows reconciled alongside HOLD — 2 conflicting rows, KPI cards, and 7 isolated rejects](docs/audit_report.png)

## Rejection rules

Each source line must be 21 numeric ASCII digits ending in `\r\n`, `\n`, or EOF:

- **`invalid`** — wrong byte length, non-ASCII bytes, non-digits, multiple line endings, or impossible calendar dates (such as `2023-02-29`).
- **`conflict`** — an `id` appearing with more than one distinct date or route. All conflicting rows for that `id` are rejected instead of guessing.
- **`duplicate`** — exact repeated copies of a non-conflicting row. The earliest copy is kept and later copies are rejected.

## Local simulation and AWS SAM

- **Local execution** uses Python, in-memory SQLite, and a simulated S3 client. The demo requires no AWS account.
- **AWS deployment** is defined in [`template.yaml`](template.yaml). The AWS SAM deployment example provisions an S3 bucket (`SSE-S3`, public access blocked, TLS-only policy), a scoped Python 3.12 Lambda function (`incoming/*` read, `processed/*` and `rejects/*` write), and CloudWatch logging with 14-day retention. Deployment requires separate AWS configuration and may incur usage-dependent charges.

| Risk / Failure Mode | Protection Built In |
|---|---|
| Duplicate S3 deliveries | Content-addressed CSV key (`processed/<sha256[:16]>.csv`) plus source-scoped summary key (`rejects/<hash>_summary.json`) preserving provenance |
| Unreconciled export | Bidirectional `SQL EXCEPT` runs in memory and raises an error before upload on mismatch |
| S3-to-Lambda infinite loops | S3 trigger listens only to `incoming/`; Lambda blocks non-`incoming/` keys and `..` paths |
| Pathological inputs / `/tmp` limits | In-memory SQLite with a 10 MiB byte cap, 250,000-row cap, and bounded inline reject list |
| Partial publication | CSV uploads first, then the audit summary uploads as the completion marker with input/output SHA-256 audit hashes |

## Optional read-only AI triage and MCP

Optional read-only tools summarize rejection metadata and run synthetic audit checks. Parsing, classification, CSV generation, and reconciliation remain deterministic. The Lambda handler never invokes an AI model.

- **AI reject triage (`src/ai_triage.py`):** Restricted to allowlisted counts and reject line metadata (no raw records or bucket names), validates exact response fields, and blocks release whenever reconciliation fails, conflicts exist, or zero rows are accepted. `demo.py` stays offline unless `--live-ai` is passed; direct calls to `triage_batch_summary()` use `ANTHROPIC_API_KEY` when set and fall back to offline rules otherwise.
- **Read-only MCP server (`src/mcp_server.py`):** Exposes two allowlisted JSON-RPC 2.0 inspection tools (`run_batch_audit` and `check_reconciliation_faults`) over stdio on the synthetic batch, with bounded 64 KiB frame reads and zero write or shell access:

```bash
echo '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' | python3 -m src.mcp_server
```

## Documentation

- [Migration and reconciliation](src/migration.py)
- [Independent verification](verify_migration.py)
- [File layout and reconciliation spec](docs/SPEC.md)
- [AWS deployment runbook](docs/RUNBOOK.md)
- [Security controls and OpSec checklist](docs/SECURITY_OPSEC.md)
