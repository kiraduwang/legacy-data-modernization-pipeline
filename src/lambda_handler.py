"""AWS Lambda entry point for the Legacy Data Modernization Pipeline.

Triggered by S3 ObjectCreated events on the `incoming/` prefix only.
Enforces prefix isolation, path-traversal blocking, input size cap, bidirectional
SQL EXCEPT reconciliation, and SHA-256 input/output chain-of-custody logging.
"""

import hashlib
import json
import logging
from contextlib import closing
from typing import Any
from urllib.parse import unquote_plus

from verify_migration import migrate, reconciles

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

INCOMING_PREFIX = "incoming/"
PROCESSED_PREFIX = "processed/"
REJECTS_PREFIX = "rejects/"
MAX_INPUT_BYTES = 10 * 1024 * 1024  # 10 MB safety cap for in-memory Lambda processing


def _get_s3_client():
    import boto3

    return boto3.client("s3")


def validate_incoming_key(key: str) -> None:
    """Reject keys outside incoming/ or containing path traversal segments."""
    if not key.startswith(INCOMING_PREFIX) or key == INCOMING_PREFIX:
        raise ValueError(f"Refusing to process key outside {INCOMING_PREFIX}: {key}")
    if ".." in key.split("/") or "\\" in key:
        raise ValueError(f"Refusing unsafe key path: {key}")


def process_s3_object(bucket: str, key: str, s3_client: Any) -> dict[str, Any]:
    """Read one incoming batch file, validate/reconcile in memory, and write outputs."""
    validate_incoming_key(key)

    obj = s3_client.get_object(Bucket=bucket, Key=key)
    raw_bytes: bytes = obj["Body"].read(MAX_INPUT_BYTES + 1)
    if len(raw_bytes) > MAX_INPUT_BYTES:
        raise ValueError(f"Input file exceeds {MAX_INPUT_BYTES} byte safety limit: {key}")

    input_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    digest = input_sha256[:16]
    rows = raw_bytes.splitlines(keepends=True)

    db, counts, csv_data = migrate(rows)
    with closing(db):
        if not reconciles(db):
            raise RuntimeError(f"Bidirectional SQL EXCEPT reconciliation failed for {key}")

        reject_rows = [
            {"line": line, "reason": reason}
            for line, reason in db.execute("SELECT line, reason FROM rejects ORDER BY line")
        ]

    csv_bytes = csv_data.encode("utf-8")
    output_csv_sha256 = hashlib.sha256(csv_bytes).hexdigest()

    processed_key = f"{PROCESSED_PREFIX}{digest}.csv"
    summary_key = f"{REJECTS_PREFIX}{digest}_summary.json"

    summary = {
        "source_bucket": bucket,
        "source_key": key,
        "input_sha256": input_sha256,
        "output_csv_sha256": output_csv_sha256,
        "total_rows": len(rows),
        "counts": counts,
        "reconciled": True,
        "processed_key": processed_key,
        "rejects": reject_rows,
    }

    s3_client.put_object(
        Bucket=bucket,
        Key=processed_key,
        Body=csv_bytes,
        ContentType="text/csv",
    )
    s3_client.put_object(
        Bucket=bucket,
        Key=summary_key,
        Body=json.dumps(summary, indent=2).encode("utf-8"),
        ContentType="application/json",
    )

    log_record = {k: v for k, v in summary.items() if k != "rejects"}
    log_record["summary_key"] = summary_key
    logger.info(json.dumps(log_record))
    return log_record


def handler(event: dict[str, Any], context: Any = None, s3_client: Any = None) -> dict[str, Any]:
    """AWS Lambda handler for S3 ObjectCreated events."""
    client = s3_client or _get_s3_client()
    results = []
    for record in event.get("Records", []):
        bucket = record["s3"]["bucket"]["name"]
        key = unquote_plus(record["s3"]["object"]["key"])
        results.append(process_s3_object(bucket, key, client))
    return {"processed_files": len(results), "results": results}
