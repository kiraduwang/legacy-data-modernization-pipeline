"""One-command local demo for reviewers (Python 3.12+ standard library only).

Runs fully offline by default (no AWS account or external API calls).
Pass --live-ai to opt into the Anthropic Messages API when ANTHROPIC_API_KEY is set.
"""

import argparse
import json
import webbrowser
from typing import Any

from scripts.build_audit_report import write_report
from scripts.local_s3 import LocalS3
from src.ai_triage import deterministic_triage, triage_batch_summary
from src.lambda_handler import handler
from src.synthetic_batch import build_synthetic_cases, serialize_cases
from verify_migration import main as run_core_verification, require

BUCKET = "local-demo-bucket"
INPUT_KEY = "incoming/sample_batch.txt"


def run_lambda_twice() -> dict[str, Any]:
    """Replay the same S3 event twice and return the stored audit summary."""
    s3 = LocalS3({(BUCKET, INPUT_KEY): serialize_cases(build_synthetic_cases())})
    event = {"Records": [{"s3": {"bucket": {"name": BUCKET}, "object": {"key": INPUT_KEY}}}]}
    first = handler(event, s3_client=s3)["results"][0]
    second = handler(event, s3_client=s3)["results"][0]
    require(first["processed_key"] == second["processed_key"], "Replay changed the CSV key")
    require(first["summary_key"] == second["summary_key"], "Replay changed the summary key")

    print(f"Processed CSV key:       {first['processed_key']}")
    print(f"Audit summary key:       {first['summary_key']}")
    print("Idempotent replay:       PASS (identical keys on duplicate S3 delivery)")
    return json.loads(s3.objects[(BUCKET, first["summary_key"])])


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the offline local pipeline demo.")
    parser.add_argument("--open", action="store_true", help="Open the HTML report in your browser.")
    parser.add_argument(
        "--live-ai",
        action="store_true",
        help="Opt into the Anthropic API for triage when ANTHROPIC_API_KEY is set.",
    )
    args = parser.parse_args()

    print("Legacy Data Modernization Pipeline\n")
    print("1. Validate 10,000 synthetic records and test 4 injected faults")
    run_core_verification()

    print("\n2. Simulate an S3 upload and duplicate-event replay")
    summary = run_lambda_twice()

    print("\n3. Evaluate read-only batch triage")
    triage = triage_batch_summary(summary) if args.live_ai else deterministic_triage(summary)
    print(json.dumps(triage, indent=2))

    print("\n4. Generate the HTML audit report")
    report_path = write_report(triage=triage)
    accepted = summary["counts"].get("accepted", 0)
    rejected = summary["total_rejects"]
    release = "RELEASE" if triage["safe_to_release"] else "HOLD"
    print(f"Audit report saved:      {report_path}")
    print(f"Accepted:                {accepted:,}")
    print(f"Rejected:                {rejected:,}")
    print("Export reconciliation:   PASS")
    print(f"Release recommendation:  {release} ({triage['severity']} severity)")

    if args.open:
        webbrowser.open(report_path.as_uri())


if __name__ == "__main__":
    main()
