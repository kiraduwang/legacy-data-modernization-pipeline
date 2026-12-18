"""Build a standalone HTML Batch Audit Report from the 10,000-row synthetic batch.

Run from the repo root: python3 -m scripts.build_audit_report
"""

import html
from contextlib import closing
from pathlib import Path
from string import Template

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


def build_report_html() -> str:
    db, counts, _ = migrate(build_synthetic_cases())
    with closing(db):
        is_reconciled = reconciles(db)
        rejects = list(db.execute("SELECT line, reason FROM rejects ORDER BY line"))
        samples = list(db.execute("SELECT id, day, route FROM exported ORDER BY id LIMIT 5"))

    return Template(TEMPLATE_PATH.read_text(encoding="utf-8")).substitute(
        status="PASS - EXPORT RECONCILED" if is_reconciled else "FAIL - RECONCILIATION MISMATCH",
        badge_color="#14532d" if is_reconciled else "#7f1d1d",
        total=f"{sum(counts.values()):,}",
        accepted=f"{counts.get('accepted', 0):,}",
        invalid=counts.get("invalid", 0),
        conflict=counts.get("conflict", 0),
        duplicate=counts.get("duplicate", 0),
        reject_count=len(rejects),
        reject_rows="\n".join(_reject_row(*row) for row in rejects),
        sample_rows="\n".join(_sample_row(*row) for row in samples),
    )


def write_report() -> Path:
    REPORT_PATH.parent.mkdir(exist_ok=True)
    REPORT_PATH.write_text(build_report_html(), encoding="utf-8")
    return REPORT_PATH


if __name__ == "__main__":
    print(f"Wrote {write_report()}")
