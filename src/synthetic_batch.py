"""Synthetic 10,000-row batch and fault-injection helpers for reconciliation tests."""

import sqlite3

from src.migration import reconciles

BASE_VALID_ROWS = 9_994

FAULTS = {
    "deletion": "DELETE FROM exported WHERE id='00000000'",
    "mutated_route": "UPDATE exported SET route='55555' WHERE id='00000000'",
    "substituted_id": "UPDATE exported SET id='99999999' WHERE id='00000000'",
    "extra_record": "INSERT INTO exported VALUES('88888888','2024-02-29','00001')",
}


def build_synthetic_cases() -> list[bytes]:
    """Return 10,000 rows: 9,993 accepted, 4 invalid, 2 conflict, and 1 duplicate."""
    base = [f"{i:08}20240229{i:05}\r\n".encode() for i in range(BASE_VALID_ROWS)]
    edge_cases = [
        base[0],                      # Exact duplicate of line 1 -> rejected as 'duplicate'
        b"000000012024022999999\n",   # Same ID as line 2 with different route -> both 'conflict'
        b"000000002023022900000",     # Non-leap-year Feb 29 -> 'invalid'
        b"short",                     # Wrong byte width -> 'invalid'
        b"\xff" * 21,                 # Non-ASCII bytes -> 'invalid'
        b"\n",                        # Blank line -> 'invalid'
    ]
    return base + edge_cases


def serialize_cases(cases: list[bytes]) -> bytes:
    """Ensure every line is newline-terminated when written to a flat batch file."""
    return b"".join(row if row.endswith(b"\n") else row + b"\n" for row in cases)


def detect_faults(db: sqlite3.Connection) -> dict[str, bool]:
    """Inject each export fault, record whether reconciliation caught it, then roll back."""
    if not reconciles(db):
        raise ValueError("Baseline export must reconcile before fault injection")
    caught = {}
    for label, sql in FAULTS.items():
        db.execute("SAVEPOINT fault")
        try:
            db.execute(sql)
            caught[label] = not reconciles(db)
        finally:
            db.execute("ROLLBACK TO fault")
            db.execute("RELEASE fault")
    return caught
