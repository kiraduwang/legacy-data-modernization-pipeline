# Operations Runbook

## Run Local Verification
```bash
python3 demo.py
python3 verify_migration.py
python3 -m unittest discover -s tests -v
```

## Deploy to AWS (Free Tier via SAM)

Run every command from the repo root. Except where noted, they work the same in PowerShell and Bash. Replace `<BucketName>` with the value from step 4.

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
3. Create an IAM user for this deployment only. It needs to manage CloudFormation, S3, Lambda, IAM roles, and CloudWatch Logs. Those rights are close to full admin, so remove its access key when you finish (step 7).
4. Create an access key for that user and save it in a named profile. Use `us-east-1` as the region.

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

The second upload shows that a repeated delivery does not create a second result.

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

Expect exactly one file in each, with the same names `demo.py` prints:
- `processed/e4937e744690cf74.csv`
- `rejects/e4937e744690cf74_summary.json`

Read the logs with the account ID already redacted. In PowerShell:

```powershell
sam logs -n MigrationFunction --stack-name legacy-data-pipeline --profile usps-demo | ForEach-Object { $_ -replace '\b\d{12}\b', '<ACCOUNT_ID>' }
```

In Bash:

```bash
sam logs -n MigrationFunction --stack-name legacy-data-pipeline --profile usps-demo | sed -E 's/\b[0-9]{12}\b/<ACCOUNT_ID>/g'
```

Expect two log records with `"reconciled": true` and counts of 9993 accepted, 4 invalid, 2 conflict, and 1 duplicate. Check that no 12-digit account ID is left before you copy anything into `README.md`.

### 7. Tear down

Empty the bucket, then delete the stack:

```bash
aws s3 rm s3://<BucketName> --recursive --profile usps-demo
sam delete --stack-name legacy-data-pipeline --profile usps-demo
```

`sam deploy` also creates a small stack named `aws-sam-cli-managed-default` that holds the uploaded code. If you use SAM for nothing else, empty its bucket and delete that stack in the CloudFormation console. Last, delete the IAM user's access key.

## Troubleshooting
- **Invalid bucket name on `sam deploy`:** Make sure the stack name is 100% lowercase (e.g., `legacy-data-pipeline`).
- **Reconciliation error (`RuntimeError`):** No file is written to `processed/`. Inspect CloudWatch Logs for the source key and re-run locally with `verify_migration.py` to isolate the failing row.
- **Rejected key (`ValueError`):** Trigger fired on a key outside `incoming/` or containing `..`. Verify the S3 notification prefix filter in `template.yaml`.
- **`sam build` cannot find Python 3.12:** Run `uv python install 3.12`, open a new terminal, and check `python3.12 --version`.
