"""AWS Lambda entry point for S3-triggered batch modernization.

Processes objects under `incoming/`, validates and reconciles records in memory,
and publishes the CSV export followed by a JSON audit summary as the completion marker.
"""

import hashlib
import io
import json
import logging
from contextlib import closing
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote_plus

from src.migration import MAX_ROWS, migrate, reconciles

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

INCOMING_PREFIX = "incoming/"
PROCESSED_PREFIX = "processed/"
REJECTS_PREFIX = "rejects/"
MAX_INPUT_BYTES = 10 * 1024 * 1024  # 10 MiB cap for in-memory Lambda processing
MAX_INPUT_ROWS = MAX_ROWS           # Bounds row/reject memory independently of byte size
MAX_SUMMARY_REJECTS = 1_000         # Caps inline reject rows written into summary JSON


def _get_s3_client():
    import boto3

    return boto3.client("s3")


def validate_incoming_key(key: str) -> None:
    """Reject keys outside incoming/ or containing path traversal segments."""
    if not key.startswith(INCOMING_PREFIX) or key == INCOMING_PREFIX:
        raise ValueError(f"Refusing to process key outside {INCOMING_PREFIX}: {key}")
    if ".." in key.split("/") or "\\" in key:
        raise ValueError(f"Refusing unsafe key path: {key}")


def _read_batch(bucket: str, key: str, s3_client: Any) -> bytes:
    """Read one incoming object while enforcing the byte limit and closing the stream."""
    validate_incoming_key(key)
    body = s3_client.get_object(Bucket=bucket, Key=key)["Body"]
    with closing(body):
        raw_bytes = body.read(MAX_INPUT_BYTES + 1)
    if len(raw_bytes) > MAX_INPUT_BYTES:
        raise ValueError(f"Input file exceeds {MAX_INPUT_BYTES} byte safety limit: {key}")
    return raw_bytes


@dataclass(frozen=True)
class BatchResult:
    """In-memory reconciliation result ready to publish to S3."""

    total_rows: int
    counts: dict[str, int]
    rejects: list[dict[str, Any]]
    total_rejects: int
    csv_bytes: bytes


def _migrate_batch(raw_bytes: bytes, key: str) -> BatchResult:
    """Stream lines into SQLite, verify bidirectional EXCEPT, and return bounded rejects."""
    # Iterating BytesIO directly avoids materializing a full list of lines and preserves bare \r.
    db, counts, csv_data = migrate(io.BytesIO(raw_bytes), max_rows=MAX_INPUT_ROWS)
    with closing(db):
        if not reconciles(db):
            raise RuntimeError(f"Bidirectional SQL EXCEPT reconciliation failed for {key}")
        total_rejects = db.execute("SELECT COUNT(*) FROM rejects").fetchone()[0]
        rejects = [
            {"line": line, "reason": reason}
            for line, reason in db.execute(
                "SELECT line, reason FROM rejects ORDER BY line LIMIT ?",
                (MAX_SUMMARY_REJECTS,),
            )
        ]
    return BatchResult(
        total_rows=sum(counts.values()),
        counts=counts,
        rejects=rejects,
        total_rejects=total_rejects,
        csv_bytes=csv_data.encode("utf-8"),
    )


def _summary_key_for(source_key: str, input_sha256: str) -> str:
    """Derive a deterministic audit key scoped to both source key and input digest."""
    provenance = hashlib.sha256(f"{source_key}\0{input_sha256}".encode("utf-8")).hexdigest()[:16]
    return f"{REJECTS_PREFIX}{provenance}_summary.json"


def _build_summary(
    bucket: str,
    key: str,
    input_sha256: str,
    batch: BatchResult,
) -> tuple[str, str, dict[str, Any]]:
    processed_key = f"{PROCESSED_PREFIX}{input_sha256[:16]}.csv"
    summary_key = _summary_key_for(key, input_sha256)
    summary = {
        "source_bucket": bucket,
        "source_key": key,
        "input_sha256": input_sha256,
        "output_csv_sha256": hashlib.sha256(batch.csv_bytes).hexdigest(),
        "total_rows": batch.total_rows,
        "counts": batch.counts,
        "reconciled": True,
        "processed_key": processed_key,
        "total_rejects": batch.total_rejects,
        "rejects_truncated": batch.total_rejects > len(batch.rejects),
        "rejects": batch.rejects,
    }
    return processed_key, summary_key, summary


def _publish_outputs(
    s3_client: Any,
    bucket: str,
    processed_key: str,
    summary_key: str,
    csv_bytes: bytes,
    summary: dict[str, Any],
) -> None:
    """Write the CSV first, then write the audit summary as the completion marker."""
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


def process_s3_object(bucket: str, key: str, s3_client: Any) -> dict[str, Any]:
    """Read one incoming batch, validate and reconcile in memory, and publish outputs."""
    raw_bytes = _read_batch(bucket, key, s3_client)
    batch = _migrate_batch(raw_bytes, key)
    input_sha256 = hashlib.sha256(raw_bytes).hexdigest()

    processed_key, summary_key, summary = _build_summary(bucket, key, input_sha256, batch)
    _publish_outputs(s3_client, bucket, processed_key, summary_key, batch.csv_bytes, summary)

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
