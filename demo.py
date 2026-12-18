"""One-command local demo for reviewers (Python 3.12+ standard library only).

Runs the 10,000-row synthetic batch, verifies bidirectional SQL EXCEPT reconciliation
and 4 fault-injection checks, executes the mocked AWS Lambda S3 flow, runs the bounded
read-only AI triage check, and builds an HTML Batch Audit Report.
"""

import argparse
import io
import json
import webbrowser
from pathlib import Path

from scripts.build_audit_report import build_report_html
from scripts.generate_sample_batch import serialize_cases
from src.ai_triage import triage_batch_summary
from src.lambda_handler import handler
from verify_migration import build_synthetic_cases, main as run_core_verification, require


class _LocalDemoS3:
    def __init__(self, initial: dict):
        self.objects = dict(initial)

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self.objects[(Bucket, Key)])}

    def put_object(self, Bucket, Key, Body, ContentType=None):
        self.objects[(Bucket, Key)] = Body


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the 30-second local pipeline demo.")
    parser.add_argument(
        "--open",
        action="store_true",
        help="Automatically open the generated HTML Batch Audit Report in your browser.",
    )
    args = parser.parse_args()

    print("=== Step 1/4: Core Batch ETL, Order-Independence & Fault Injection ===")
    run_core_verification()

    print("\n=== Step 2/4: Simulated AWS S3 -> Lambda Flow (Idempotency Check) ===")
    payload = serialize_cases(build_synthetic_cases())
    s3 = _LocalDemoS3({("local-demo-bucket", "incoming/sample_batch.txt"): payload})
    event = {
        "Records": [
            {"s3": {"bucket": {"name": "local-demo-bucket"}, "object": {"key": "incoming/sample_batch.txt"}}}
        ]
    }
    first = handler(event, s3_client=s3)["results"][0]
    second = handler(event, s3_client=s3)["results"][0]
    require(first["processed_key"] == second["processed_key"], "Replay changed the output key")
    print(f"Processed CSV key:  {first['processed_key']}")
    print(f"Audit JSON key:     {first['summary_key']}")
    print("Idempotent replay:  PASS (identical output key on duplicate S3 trigger)")

    print("\n=== Step 3/4: Read-Only AI Reject Triage (PII-Free + Schema-Gated) ===")
    summary_json = json.loads(s3.objects[("local-demo-bucket", first["summary_key"])].decode("utf-8"))
    triage = triage_batch_summary(summary_json)
    print(json.dumps(triage, indent=2))

    print("\n=== Step 4/4: Generate HTML Batch Audit Report ===")
    out_dir = Path(__file__).resolve().parent / "reports"
    out_dir.mkdir(exist_ok=True)
    report_path = out_dir / "batch_audit_report.html"
    report_path.write_text(build_report_html(), encoding="utf-8")
    print(f"Audit report saved: {report_path}")
    print("Open that file in any browser to inspect KPI counts, rejected lines, and sample rows.")

    if args.open:
        webbrowser.open(report_path.as_uri())


if __name__ == "__main__":
    main()
