"""Core fixed-width batch ETL and local verification harness.

Python 3.12+ standard library only. No AWS credentials or external packages required.
"""

import csv
import datetime
import io
import sqlite3
from typing import Iterable


def require(condition: bool, message: str) -> None:
    """Raise if a check fails. Unlike assert, this still runs under python -O."""
    if not condition:
        raise RuntimeError(message)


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
    require(sum(counts.values()) == len(rows_list), "Row accounting mismatch")
    return db, counts, buf.getvalue()


def reconciles(db: sqlite3.Connection) -> bool:
    """Verify exact set equality between accepted and exported tables via bidirectional EXCEPT."""
    for left, right in (("accepted", "exported"), ("exported", "accepted")):
        if db.execute(f"SELECT * FROM {left} EXCEPT SELECT * FROM {right}").fetchone():
            return False
    return True


def build_synthetic_cases() -> list[bytes]:
    """Return the 10,000-row synthetic batch covering valid, duplicate, conflict, and invalid cases."""
    base = [f"{i:08}20240229{i:05}\r\n".encode() for i in range(9994)]
    return base + [
        base[0],
        b"000000012024022999999\n",
        b"000000002023022900000",
        b"short",
        b"\xff" * 21,
        b"\n",
    ]


def main() -> None:
    cases = build_synthetic_cases()
    db, counts, data = migrate(cases)
    expected_counts = {"invalid": 4, "conflict": 2, "duplicate": 1, "accepted": 9993}
    require(counts == expected_counts, f"Unexpected counts: {counts}")
    require(reconciles(db), "Accepted and exported rows do not match")
    print("10000 synthetic rows:", counts)

    expected = [(f"{i:08}", "2024-02-29", f"{i:05}") for i in range(9994) if i != 1]
    exported = list(db.execute("SELECT * FROM exported ORDER BY id"))
    require(exported == expected, "Exported rows differ from the expected rows")
    print("PASS: Independent expected rows, leading zeros, leap day, CSV round trip")

    replay_db, _, replay_data = migrate(list(reversed(cases)))
    replay_db.close()
    require(replay_data == data, "Reversed input changed the export")
    print("PASS: Same accepted output after reordered local replay")

    faults = [
        "DELETE FROM exported WHERE id='00000000'",
        "UPDATE exported SET route='55555' WHERE id='00000000'",
        "UPDATE exported SET id='99999999' WHERE id='00000000'",
        "INSERT INTO exported VALUES('88888888','2024-02-29','00001')",
    ]
    for fault in faults:
        db.execute("SAVEPOINT fault")
        db.execute(fault)
        require(not reconciles(db), f"Fault not detected: {fault}")
        db.execute("ROLLBACK TO fault")
        db.execute("RELEASE fault")
    db.close()
    print("PASS: Detected deletion, changed field, substituted ID and extra record")
    print("Local simulation only. No AWS resources used.")


if __name__ == "__main__":
    main()
