# Operations Runbook

## Run Local Verification
```bash
python3 demo.py
python3 verify_migration.py
python3 -m unittest discover -s tests -v
```

## Deploy to AWS (Free Tier via SAM)
1. Configure a dedicated IAM deployer profile (`aws configure --profile usps-demo`) and set a $1 AWS Budgets alert (see `docs/SECURITY_OPSEC.md`).
2. Build and deploy using an **all-lowercase stack name** (for example, `legacy-data-pipeline`) because S3 bucket names reject uppercase letters:
   ```bash
   sam validate --lint
   sam build
   sam deploy --guided --profile usps-demo
   ```
3. Generate and upload a 10,000-row test batch twice (to prove idempotency):
   ```bash
   python3 -m scripts.generate_sample_batch
   aws s3 cp sample_batch.txt s3://<BucketName>/incoming/sample_batch.txt --profile usps-demo
   aws s3 cp sample_batch.txt s3://<BucketName>/incoming/sample_batch.txt --profile usps-demo
   ```
4. Check outputs and logs:
   ```bash
   aws s3 ls s3://<BucketName>/processed/ --profile usps-demo
   aws s3 ls s3://<BucketName>/rejects/ --profile usps-demo
   sam logs -n MigrationFunction --stack-name legacy-data-pipeline --profile usps-demo
   ```

## Tear Down Cleanly
Empty the S3 bucket first, then delete the stack:
```bash
aws s3 rm s3://<BucketName> --recursive --profile usps-demo
sam delete --stack-name legacy-data-pipeline --profile usps-demo
```

## Troubleshooting
- **Invalid bucket name on `sam deploy`:** Make sure the stack name is 100% lowercase (e.g., `legacy-data-pipeline`).
- **Reconciliation error (`RuntimeError`):** No file is written to `processed/`. Inspect CloudWatch Logs for the source key and re-run locally with `verify_migration.py` to isolate the failing row.
- **Rejected key (`ValueError`):** Trigger fired on a key outside `incoming/` or containing `..`. Verify the S3 notification prefix filter in `template.yaml`.
