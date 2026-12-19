"""Core fixed-width batch ETL: parse, reject, export, and reconcile in SQLite."""

import csv
import datetime
import io
import sqlite3
from typing import Iterable

SCHEMA_SQL = """
CREATE TABLE stage(line INTEGER PRIMARY KEY, id TEXT, day TEXT, route TEXT);
CREATE TABLE rejects(line INTEGER PRIMARY KEY, reason TEXT);
CREATE TABLE exported(id TEXT PRIMARY KEY, day TEXT, route TEXT);
"""

CLASSIFY_SQL = """
CREATE VIEW conflicts AS
SELECT id FROM stage
GROUP BY id
HAVING COUNT(DISTINCT day) > 1 OR COUNT(DISTINCT route) > 1;

INSERT INTO rejects
SELECT line, 'conflict' FROM stage WHERE id IN conflicts;

INSERT INTO rejects
SELECT line, 'duplicate' FROM stage
WHERE id NOT IN conflicts
  AND line NOT IN (SELECT MIN(line) FROM stage GROUP BY id);

CREATE VIEW accepted AS
SELECT id, day, route FROM stage
WHERE line NOT IN (SELECT line FROM rejects);
"""


def parse_row(raw: bytes) -> tuple[str, str, str]:
    """Split one 21-byte row into id, ISO day, and route. Raise ValueError if it is invalid."""
    text = raw.removesuffix(b"\r\n").removesuffix(b"\n").decode("ascii")
    if len(text) != 21 or not text.isdigit():
        raise ValueError("Expected 21 ASCII digits")
    iso_day = datetime.datetime.strptime(text[8:16], "%Y%m%d").date().isoformat()
    return text[:8], iso_day, text[16:]


def _load_stage(db: sqlite3.Connection, rows: list[bytes]) -> None:
    for line, raw in enumerate(rows, 1):
        try:
            db.execute("INSERT INTO stage VALUES (?, ?, ?, ?)", (line, *parse_row(raw)))
        except ValueError:
            db.execute("INSERT INTO rejects VALUES (?, 'invalid')", (line,))


def _export_csv(db: sqlite3.Connection) -> str:
    """Write accepted rows to CSV, then load that CSV back so it can be reconciled."""
    buffer = io.StringIO()
    csv.writer(buffer).writerows(db.execute("SELECT * FROM accepted ORDER BY id"))
    csv_data = buffer.getvalue()
    db.executemany("INSERT INTO exported VALUES (?, ?, ?)", csv.reader(io.StringIO(csv_data)))
    return csv_data


def migrate(rows: Iterable[bytes]) -> tuple[sqlite3.Connection, dict[str, int], str]:
    """Load rows into SQLite, isolate rejects, and export CSV. The caller closes the database."""
    rows = list(rows)
    db = sqlite3.connect(":memory:")
    db.executescript(SCHEMA_SQL)
    _load_stage(db, rows)
    db.executescript(CLASSIFY_SQL)
    csv_data = _export_csv(db)

    counts = dict(db.execute("SELECT reason, COUNT(*) FROM rejects GROUP BY reason"))
    counts["accepted"] = db.execute("SELECT COUNT(*) FROM exported").fetchone()[0]
    if sum(counts.values()) != len(rows):
        raise RuntimeError("Row accounting mismatch")
    return db, counts, csv_data


def reconciles(db: sqlite3.Connection) -> bool:
    """Verify exact set equality between accepted and exported tables via bidirectional EXCEPT."""
    for left, right in (("accepted", "exported"), ("exported", "accepted")):
        if db.execute(f"SELECT * FROM {left} EXCEPT SELECT * FROM {right}").fetchone():
            return False
    return True
