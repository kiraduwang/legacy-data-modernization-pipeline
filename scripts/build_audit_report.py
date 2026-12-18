"""Generate a standalone HTML Batch Audit Report from the 10,000-row verification run.

Zero external dependencies. Opens directly in any browser for reviewer/operator inspection.
"""

import html
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.migration import migrate, reconciles  # noqa: E402
from src.synthetic_batch import build_synthetic_cases  # noqa: E402


def build_report_html() -> str:
    cases = build_synthetic_cases()
    db, counts, _ = migrate(cases)
    is_reconciled = reconciles(db)
    reject_rows = list(db.execute("SELECT line, reason FROM rejects ORDER BY line"))
    sample_accepted = list(db.execute("SELECT id, day, route FROM exported ORDER BY id LIMIT 5"))
    db.close()

    total = sum(counts.values())
    status_badge = "PASS - ZERO SILENT CORRUPTION" if is_reconciled else "FAIL - RECONCILIATION MISMATCH"
    badge_bg = "#14532d" if is_reconciled else "#7f1d1d"

    reject_tr = "\n".join(
        f"<tr><td>{line}</td><td><span class='tag tag-{html.escape(reason)}'>{html.escape(reason)}</span></td></tr>"
        for line, reason in reject_rows
    )
    sample_tr = "\n".join(
        f"<tr><td><code>{html.escape(rid)}</code></td><td><code>{html.escape(day)}</code></td><td><code>{html.escape(route)}</code></td></tr>"
        for rid, day, route in sample_accepted
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Legacy Data Modernization Pipeline - Batch Audit Report</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #f8fafc; color: #0f172a; margin: 0; padding: 32px 20px; }}
  .wrap {{ max-width: 920px; margin: 0 auto; }}
  header {{ display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; margin-bottom: 24px; }}
  h1 {{ margin: 0; font-size: 22px; }}
  .sub {{ color: #475569; font-size: 14px; margin-top: 4px; }}
  .badge {{ background: {badge_bg}; color: #fff; padding: 6px 12px; border-radius: 6px; font-size: 12px; font-weight: 600; letter-spacing: 0.4px; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; margin-bottom: 24px; }}
  .card {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 16px; }}
  .card .label {{ font-size: 12px; color: #64748b; text-transform: uppercase; letter-spacing: 0.5px; }}
  .card .val {{ font-size: 28px; font-weight: 700; margin-top: 6px; }}
  .panel {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 20px; margin-bottom: 20px; }}
  h2 {{ margin: 0 0 12px 0; font-size: 16px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 14px; }}
  th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid #e2e8f0; }}
  th {{ color: #475569; font-weight: 600; font-size: 12px; text-transform: uppercase; }}
  .tag {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 12px; font-weight: 600; }}
  .tag-invalid {{ background: #fee2e2; color: #991b1b; }}
  .tag-conflict {{ background: #fef3c7; color: #92400e; }}
  .tag-duplicate {{ background: #e0f2fe; color: #075985; }}
  code {{ background: #f1f5f9; padding: 2px 5px; border-radius: 4px; }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>Legacy Data Modernization Pipeline</h1>
      <div class="sub">Batch Audit Report | 21-Byte Fixed-Width ASCII -> SQLite Reconciliation -> CSV</div>
    </div>
    <div class="badge">{status_badge}</div>
  </header>

  <div class="grid">
    <div class="card"><div class="label">Total Rows</div><div class="val">{total:,}</div></div>
    <div class="card"><div class="label">Accepted</div><div class="val">{counts.get("accepted", 0):,}</div></div>
    <div class="card"><div class="label">Invalid</div><div class="val">{counts.get("invalid", 0)}</div></div>
    <div class="card"><div class="label">Conflict</div><div class="val">{counts.get("conflict", 0)}</div></div>
    <div class="card"><div class="label">Duplicate</div><div class="val">{counts.get("duplicate", 0)}</div></div>
  </div>

  <div class="panel">
    <h2>Isolated Rejects ({len(reject_rows)} Rows)</h2>
    <table>
      <thead><tr><th>Source Line</th><th>Reject Reason</th></tr></thead>
      <tbody>{reject_tr}</tbody>
    </table>
  </div>

  <div class="panel">
    <h2>Sample Exported Rows (Leading Zeros &amp; ISO Dates Preserved)</h2>
    <table>
      <thead><tr><th>ID (8-char)</th><th>Date (ISO-8601)</th><th>Route (5-char)</th></tr></thead>
      <tbody>{sample_tr}</tbody>
    </table>
  </div>
</div>
</body>
</html>
"""


def main() -> None:
    out_dir = ROOT / "reports"
    out_dir.mkdir(exist_ok=True)
    out_path = out_dir / "batch_audit_report.html"
    out_path.write_text(build_report_html(), encoding="utf-8")
    print(f"Wrote {out_path}")


if __name__ == "__main__":
    main()
