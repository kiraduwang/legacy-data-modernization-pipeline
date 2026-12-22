"""Core fixed-width batch ETL: parse, classify, export, and reconcile in SQLite."""

import csv
import datetime
import io
import sqlite3
from typing import Iterable

ROW_WIDTH = 21
ID_SLICE = slice(0, 8)       # 8-digit zero-padded record ID
DAY_SLICE = slice(8, 16)     # YYYYMMDD calendar date (including leap days)
ROUTE_SLICE = slice(16, 21)  # 5-digit zero-padded route code
MAX_ROWS = 250_000           # Upper bound for in-memory SQLite staging

SCHEMA_SQL = """
CREATE TABLE stage(line INTEGER PRIMARY KEY, id TEXT, day TEXT, route TEXT);
CREATE TABLE rejects(line INTEGER PRIMARY KEY, reason TEXT);
CREATE TABLE exported(id TEXT PRIMARY KEY, day TEXT, route TEXT);
"""

CLASSIFY_SQL = """
-- Reject every valid row for an ID with inconsistent dates or routes.
CREATE VIEW conflicts AS
SELECT id FROM stage
GROUP BY id
HAVING COUNT(DISTINCT day) > 1 OR COUNT(DISTINCT route) > 1;

INSERT INTO rejects
SELECT line, 'conflict' FROM stage WHERE id IN conflicts;

-- For remaining IDs, keep the earliest identical copy and reject later duplicates.
INSERT INTO rejects
SELECT line, 'duplicate' FROM stage
WHERE id NOT IN conflicts
  AND line NOT IN (SELECT MIN(line) FROM stage GROUP BY id);

-- Export staged rows that have no recorded rejection.
CREATE VIEW accepted AS
SELECT id, day, route FROM stage
WHERE line NOT IN (SELECT line FROM rejects);
"""


def _strip_single_line_ending(raw: bytes) -> bytes:
    """Remove at most one trailing CRLF or LF terminator."""
    if raw.endswith(b"\r\n"):
        return raw[:-2]
    if raw.endswith(b"\n"):
        return raw[:-1]
    return raw


def parse_row(raw: bytes) -> tuple[str, str, str]:
    """Split one 21-byte ASCII row into (id, iso_day, route). Raise ValueError if invalid."""
    text = _strip_single_line_ending(raw).decode("ascii")
    if len(text) != ROW_WIDTH or not text.isdigit():
        raise ValueError("Expected 21 ASCII digits")
    iso_day = datetime.datetime.strptime(text[DAY_SLICE], "%Y%m%d").date().isoformat()
    return text[ID_SLICE], iso_day, text[ROUTE_SLICE]


def _stage_rows(db: sqlite3.Connection, rows: Iterable[bytes], max_rows: int) -> int:
    """Route each source line into either stage (valid format) or rejects ('invalid')."""
    total_rows = 0
    for line, raw in enumerate(rows, 1):
        if line > max_rows:
            raise ValueError(f"Input exceeds {max_rows:,} row safety limit")
        total_rows = line
        try:
            db.execute("INSERT INTO stage VALUES (?, ?, ?, ?)", (line, *parse_row(raw)))
        except ValueError:
            db.execute("INSERT INTO rejects VALUES (?, 'invalid')", (line,))
    return total_rows


def _export_and_reload_csv(db: sqlite3.Connection) -> str:
    """Write accepted rows to CSV, then reload that CSV into SQLite for reconciliation."""
    buffer = io.StringIO()
    csv.writer(buffer).writerows(db.execute("SELECT * FROM accepted ORDER BY id"))
    csv_data = buffer.getvalue()
    db.executemany("INSERT INTO exported VALUES (?, ?, ?)", csv.reader(io.StringIO(csv_data)))
    return csv_data


def migrate(
    rows: Iterable[bytes], max_rows: int = MAX_ROWS
) -> tuple[sqlite3.Connection, dict[str, int], str]:
    """Load rows into in-memory SQLite, isolate rejects, and export CSV. Caller closes db."""
    db = sqlite3.connect(":memory:")
    try:
        db.executescript(SCHEMA_SQL)
        total_rows = _stage_rows(db, rows, max_rows=max_rows)
        db.executescript(CLASSIFY_SQL)
        csv_data = _export_and_reload_csv(db)

        counts = dict(db.execute("SELECT reason, COUNT(*) FROM rejects GROUP BY reason"))
        counts["accepted"] = db.execute("SELECT COUNT(*) FROM exported").fetchone()[0]
        if sum(counts.values()) != total_rows:
            raise RuntimeError("Row accounting mismatch")
        return db, counts, csv_data
    except Exception:
        db.close()
        raise


def reconciles(db: sqlite3.Connection) -> bool:
    """Verify exact equality between accepted and exported tables via bidirectional EXCEPT.

    Both tables hold at most one row per unique ID (accepted keeps MIN(line) for
    non-conflicting IDs; exported enforces id PRIMARY KEY), so bidirectional EXCEPT
    checks exact row equality across all fields.
    """
    for left, right in (("accepted", "exported"), ("exported", "accepted")):
        if db.execute(f"SELECT * FROM {left} EXCEPT SELECT * FROM {right}").fetchone():
            return False
    return True
