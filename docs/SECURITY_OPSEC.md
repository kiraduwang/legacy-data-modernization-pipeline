# AWS Security Hardening & OpSec Guide

## Controls Built Into the Stack
- **Encryption at rest:** S3 bucket enforces SSE-S3 (`AES256`) on all stored objects.
- **Encryption in transit:** S3 bucket policy denies any request where `aws:SecureTransport` is `false`.
- **No public exposure:** All four S3 Block Public Access settings are enabled.
- **Least-privilege IAM:** Lambda can only `s3:GetObject` from `incoming/*` and `s3:PutObject` to `processed/*` and `rejects/*`.
- **Input and loop guards:** Lambda refuses keys outside `incoming/`, blocks `..` path traversal, and caps input reads at 10 MB.
- **Chain of custody:** Every run logs both `input_sha256` and `output_csv_sha256` alongside reconciliation status.
- **Automated leak gate:** `tests/test_security_hygiene.py` fails CI if an AWS key (`AKIA`/`ASIA`) or unredacted 12-digit AWS account ARN appears in the repo.

## Operator OpSec Checklist (Before Deploying)
1. Enable MFA on your AWS root user and never use root access keys.
2. Create a dedicated IAM deployer user and configure a named local profile (`aws configure --profile usps-demo`) directly in your terminal.
3. Never paste AWS passwords, access keys, or secrets into any AI chat or commit `samconfig.toml`.
4. Set a $1 monthly AWS Budgets alert before running `sam deploy`.
5. Run AWS deploy/upload commands yourself or approve each command individually in Claude Code (never use auto-approve with active AWS credentials).
6. Redact your 12-digit AWS Account ID to `<ACCOUNT_ID>` before adding CloudWatch log output to `README.md`.
7. After verifying the live smoke test, deactivate or delete the temporary IAM access key if you no longer need it.
