"""Core fixed-width batch ETL: parse, reject, export, and reconcile in SQLite."""

import csv
import datetime
import io
import sqlite3
from typing import Iterable


def migrate(rows: Iterable[bytes]) -> tuple[sqlite3.Connection, dict[str, int], str]:
    """Parse 21-byte fixed-width ASCII rows into SQLite, isolate rejects, and export CSV."""
    rows_list = list(rows)
    db = sqlite3.connect(":memory:")
    db.executescript(
        """
        CREATE TABLE stage(line INTEGER PRIMARY KEY, id TEXT, day TEXT, route TEXT);
        CREATE TABLE rejects(line INTEGER PRIMARY KEY, reason TEXT);
        CREATE TABLE exported(id TEXT PRIMARY KEY, day TEXT, route TEXT);
        """
    )

    for i, raw in enumerate(rows_list, 1):
        try:
            text = raw.removesuffix(b"\n").removesuffix(b"\r").decode("ascii")
            if len(text) != 21 or not text.isdigit():
                raise ValueError("Expected 21 ASCII digits")
            iso_day = datetime.datetime.strptime(text[8:16], "%Y%m%d").date().isoformat()
            db.execute(
                "INSERT INTO stage VALUES (?, ?, ?, ?)",
                (i, text[:8], iso_day, text[16:]),
            )
        except ValueError:
            db.execute("INSERT INTO rejects VALUES (?, 'invalid')", (i,))

    db.executescript(
        """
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
    )

    buf = io.StringIO()
    csv.writer(buf).writerows(db.execute("SELECT * FROM accepted ORDER BY id"))
    db.executemany(
        "INSERT INTO exported VALUES (?, ?, ?)",
        csv.reader(io.StringIO(buf.getvalue())),
    )

    counts = dict(db.execute("SELECT reason, COUNT(*) FROM rejects GROUP BY reason"))
    counts["accepted"] = db.execute("SELECT COUNT(*) FROM exported").fetchone()[0]
    if sum(counts.values()) != len(rows_list):
        raise RuntimeError("Row accounting mismatch")
    return db, counts, buf.getvalue()


def reconciles(db: sqlite3.Connection) -> bool:
    """Verify exact set equality between accepted and exported tables via bidirectional EXCEPT."""
    for left, right in (("accepted", "exported"), ("exported", "accepted")):
        if db.execute(f"SELECT * FROM {left} EXCEPT SELECT * FROM {right}").fetchone():
            return False
    return True
