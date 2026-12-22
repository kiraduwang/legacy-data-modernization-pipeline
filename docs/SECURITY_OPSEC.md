# AWS Security Hardening & OpSec Guide

## Controls Built Into the Stack
- **Encryption at rest:** S3 bucket configures SSE-S3 (`AES256`) as default bucket encryption.
- **Encryption in transit:** S3 bucket policy denies any request where `aws:SecureTransport` is `false`.
- **No public exposure:** All four S3 Block Public Access settings are enabled.
- **Least-privilege IAM:** Lambda can only `s3:GetObject` from `incoming/*` and `s3:PutObject` to `processed/*` and `rejects/*`.
- **Input and loop guards:** Lambda refuses keys outside `incoming/`, blocks `..` path traversal, caps input reads at 10 MiB and 250,000 rows, and bounds inline reject entries in the summary JSON.
- **Audit hashes & completion marker:** Successful runs log both `input_sha256` and `output_csv_sha256` alongside reconciliation status. Consumers should verify the `rejects/*_summary.json` completion marker and its `output_csv_sha256` before loading the CSV.
- **Automated leak gate:** `tests/test_security_hygiene.py` fails CI if an AWS key (`AKIA`/`ASIA`) or unredacted 12-digit AWS account ARN appears in the repo.

## Operator OpSec Checklist (Before Deploying)
1. Enable MFA on your AWS root user and never use root access keys.
2. Prefer temporary federated credentials (IAM Identity Center / assumed role) over a long-lived IAM access key. If you create a temporary deployer user, configure a named local profile (`aws configure --profile usps-demo`) directly in your terminal and delete the key when finished.
3. Never paste AWS passwords, access keys, or secrets into any AI chat or commit `samconfig.toml`.
4. Set a $1 monthly AWS Budgets alert before running `sam deploy` (note: alerts notify you of spend but do not enforce a hard spending cap).
5. Run AWS deploy/upload commands yourself or approve each command individually (never use auto-approve with active AWS credentials).
6. Redact your 12-digit AWS Account ID to `<ACCOUNT_ID>` before adding CloudWatch log output to documentation.
7. After verifying the live smoke test, revoke or delete any temporary deployment credentials you no longer need.
