# Operations Runbook

## Run Local Verification
```bash
python3 demo.py
python3 verify_migration.py
python3 -m unittest discover -s tests -v
```

## Deploy to AWS (SAM Deployment Example)

Run every command from the repo root. Except where noted, they work the same in PowerShell and Bash. Replace `<BucketName>` with the value from step 4. AWS usage may incur charges depending on your account tier and volume; a Budgets alert notifies you but does not enforce a hard spending cap.

### 1. Install the tools (once)

On Windows:

```powershell
winget install --id Amazon.AWSCLI -e
winget install --id Amazon.SAM-CLI -e
uv python install 3.12
```

Open a new terminal, then confirm all three answer. `sam build` needs a `python3.12` command because the Lambda runs Python 3.12.

```bash
aws --version
sam --version
python3.12 --version
```

### 2. Prepare the AWS account (once)

Do this yourself in the AWS Console. Never paste keys or passwords into a chat.

1. Turn on MFA for the root user.
2. Create a $1 monthly budget alert under **Billing and Cost Management > Budgets**.
3. Prefer **temporary federated credentials** (IAM Identity Center / `aws sso login` or an assumed deployment role) over a long-lived IAM access key. If you use a temporary deployment IAM user instead, grant only the CloudFormation, S3, Lambda, IAM, and CloudWatch Logs permissions needed for the deploy, and delete its access key immediately after step 7.
4. Configure a named local profile (`usps-demo`) in `us-east-1` and verify it:

```bash
aws configure --profile usps-demo
aws sts get-caller-identity --profile usps-demo
```

The second command prints your account ID. Do not share or commit its output.

### 3. Validate and build

```bash
sam validate --lint --region us-east-1
sam build
```

### 4. Deploy

Keep the stack name all lowercase, because S3 bucket names reject uppercase letters. SAM lists the changes and waits for your `y` before it creates anything.

```bash
sam deploy --stack-name legacy-data-pipeline --resolve-s3 --capabilities CAPABILITY_IAM --confirm-changeset --profile usps-demo
```

The output ends with `BucketName`. That is your `<BucketName>`.

### 5. Upload the sample batch twice

Use a unique, immutable incoming key for each distinct batch. Reuse a key only when replaying identical content; this handler does not retrieve specific S3 object versions. Uploading the same file twice under the same key demonstrates that repeated deliveries stay idempotent:

```bash
python3 -m scripts.generate_sample_batch
aws s3 cp sample_batch.txt s3://<BucketName>/incoming/sample_batch.txt --profile usps-demo
aws s3 cp sample_batch.txt s3://<BucketName>/incoming/sample_batch.txt --profile usps-demo
```

### 6. Check the result

Give the Lambda about 30 seconds, then list the outputs:

```bash
aws s3 ls s3://<BucketName>/processed/ --profile usps-demo
aws s3 ls s3://<BucketName>/rejects/ --profile usps-demo
```

Expect one file in each prefix, matching the keys `demo.py` prints (treat the summary JSON as the completion marker and verify its `processed_key` and `output_csv_sha256` before consuming the CSV):
- `processed/e4937e744690cf74.csv`
- `rejects/b8721d2d1e5059ef_summary.json`

Read the logs with the account ID already redacted. In PowerShell:

```powershell
sam logs -n MigrationFunction --stack-name legacy-data-pipeline --profile usps-demo | ForEach-Object { $_ -replace '\b\d{12}\b', '<ACCOUNT_ID>' }
```

In Bash:

```bash
sam logs -n MigrationFunction --stack-name legacy-data-pipeline --profile usps-demo | sed -E 's/\b[0-9]{12}\b/<ACCOUNT_ID>/g'
```

Expect **at least two** successful log records (S3 event delivery is at-least-once) with `"reconciled": true` and counts of 9993 accepted, 4 invalid, 2 conflict, and 1 duplicate. Check that no 12-digit account ID is left before copying any output into documentation.

### 7. Tear down

Empty the bucket, then delete the stack:

```bash
aws s3 rm s3://<BucketName> --recursive --profile usps-demo
sam delete --stack-name legacy-data-pipeline --profile usps-demo
```

`sam deploy` also creates a small stack named `aws-sam-cli-managed-default` that holds the uploaded code. If you use SAM for nothing else, empty its bucket and delete that stack in the CloudFormation console. Last, revoke or delete any temporary deployment credentials.

## Troubleshooting
- **Invalid bucket name on `sam deploy`:** Make sure the stack name is 100% lowercase (e.g., `legacy-data-pipeline`).
- **Reconciliation error (`RuntimeError`):** No file is written to `processed/`. Inspect CloudWatch Logs for the `source_key`, download that specific incoming batch file locally, and replay it through `src.migration.migrate()` to isolate the mismatch (note: `verify_migration.py` exercises synthetic fixtures only).
- **Rejected key (`ValueError`):** Trigger fired on a key outside `incoming/` or containing `..`. Verify the S3 notification prefix filter in `template.yaml`.
- **`sam build` cannot find Python 3.12:** Run `uv python install 3.12`, open a new terminal, and check `python3.12 --version`.
