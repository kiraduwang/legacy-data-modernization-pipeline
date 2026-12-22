"""Build a standalone HTML Batch Audit Report from the 10,000-row synthetic batch.

Run from the repo root: python3 -m scripts.build_audit_report
"""

import html
from contextlib import closing
from pathlib import Path
from string import Template
from typing import Any

from src.ai_triage import deterministic_triage
from src.migration import migrate, reconciles
from src.synthetic_batch import build_synthetic_cases

TEMPLATE_PATH = Path(__file__).with_name("report_template.html")
REPORT_PATH = Path(__file__).resolve().parent.parent / "reports" / "batch_audit_report.html"


def _reject_row(line: int, reason: str) -> str:
    reason = html.escape(reason)
    return f"<tr><td>{line}</td><td><span class='tag tag-{reason}'>{reason}</span></td></tr>"


def _sample_row(*values: str) -> str:
    cells = "".join(f"<td><code>{html.escape(value)}</code></td>" for value in values)
    return f"<tr>{cells}</tr>"


def build_report_html(triage: dict[str, Any] | None = None) -> str:
    db, counts, _ = migrate(build_synthetic_cases())
    with closing(db):
        is_reconciled = reconciles(db)
        rejects = list(db.execute("SELECT line, reason FROM rejects ORDER BY line"))
        samples = list(db.execute("SELECT id, day, route FROM exported ORDER BY id LIMIT 5"))

    total_rows = sum(counts.values())
    if triage is None:
        triage = deterministic_triage(
            {
                "total_rows": total_rows,
                "counts": counts,
                "reconciled": is_reconciled,
                "rejects": [{"line": line, "reason": reason} for line, reason in rejects],
            }
        )
    accepted = counts.get("accepted", 0)
    conflicts = counts.get("conflict", 0)

    if triage["safe_to_release"]:
        release_status = "RELEASE — READY TO LOAD"
        release_color = "#14532d"
    elif conflicts > 0:
        release_status = f"HOLD — {conflicts} CONFLICTING ROWS"
        release_color = "#b45309"
    else:
        release_status = "HOLD — BLOCKED BY SAFETY GATE"
        release_color = "#991b1b"

    return Template(TEMPLATE_PATH.read_text(encoding="utf-8")).substitute(
        status=(
            f"PASS — {accepted:,} ROWS RECONCILED"
            if is_reconciled
            else "FAIL — RECONCILIATION MISMATCH"
        ),
        badge_color="#14532d" if is_reconciled else "#991b1b",
        release_status=release_status,
        release_color=release_color,
        triage_note=html.escape(
            f"{triage['root_cause_hypothesis']} {triage['recommended_action']}"
        ),
        total=f"{total_rows:,}",
        accepted=f"{accepted:,}",
        invalid=counts.get("invalid", 0),
        conflict=conflicts,
        duplicate=counts.get("duplicate", 0),
        reject_count=len(rejects),
        reject_rows="\n".join(_reject_row(*row) for row in rejects),
        sample_rows="\n".join(_sample_row(*row) for row in samples),
    )


def write_report(triage: dict[str, Any] | None = None) -> Path:
    REPORT_PATH.parent.mkdir(exist_ok=True)
    REPORT_PATH.write_text(build_report_html(triage=triage), encoding="utf-8")
    return REPORT_PATH


if __name__ == "__main__":
    print(f"Wrote {write_report()}")
