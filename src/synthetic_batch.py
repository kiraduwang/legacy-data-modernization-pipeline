"""Synthetic 10,000-row batch and the faults used to prove reconciliation works."""

import sqlite3

from src.migration import reconciles

FAULTS = {
    "deletion": "DELETE FROM exported WHERE id='00000000'",
    "mutated_route": "UPDATE exported SET route='55555' WHERE id='00000000'",
    "substituted_id": "UPDATE exported SET id='99999999' WHERE id='00000000'",
    "extra_record": "INSERT INTO exported VALUES('88888888','2024-02-29','00001')",
}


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


def serialize_cases(cases: list[bytes]) -> bytes:
    """Ensure every line is newline-terminated when written to a flat batch file."""
    return b"".join(row if row.endswith(b"\n") else row + b"\n" for row in cases)


def detect_faults(db: sqlite3.Connection) -> dict[str, bool]:
    """Inject each fault, record whether reconciliation caught it, then undo it."""
    caught = {}
    for label, sql in FAULTS.items():
        db.execute("SAVEPOINT fault")
        db.execute(sql)
        caught[label] = not reconciles(db)
        db.execute("ROLLBACK TO fault")
        db.execute("RELEASE fault")
    return caught
