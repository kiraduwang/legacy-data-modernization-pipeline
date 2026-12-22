"""Verify the pipeline locally against the 10,000-row synthetic batch.

Python 3.12+ standard library only. No AWS credentials or external packages required.
"""

from contextlib import closing

from src.migration import migrate, reconciles
from src.synthetic_batch import BASE_VALID_ROWS, build_synthetic_cases, detect_faults


def require(condition: bool, message: str) -> None:
    """Raise if a check fails. Unlike assert, this still runs under python -O."""
    if not condition:
        raise RuntimeError(message)


def main() -> None:
    cases = build_synthetic_cases()
    db, counts, data = migrate(cases)
    with closing(db):
        expected_counts = {"invalid": 4, "conflict": 2, "duplicate": 1, "accepted": 9993}
        require(counts == expected_counts, f"Unexpected counts: {counts}")
        require(reconciles(db), "Accepted and exported rows do not match")
        print("10000 synthetic rows:", counts)

        # ID 00000001 has conflicting routes in the synthetic batch, so both copies are rejected.
        expected = [(f"{i:08}", "2024-02-29", f"{i:05}") for i in range(BASE_VALID_ROWS) if i != 1]
        exported = list(db.execute("SELECT * FROM exported ORDER BY id"))
        require(exported == expected, "Exported rows differ from the expected rows")
        print("PASS: Independent expected rows, leading zeros, leap day, CSV round trip")

        replay_db, _, replay_data = migrate(list(reversed(cases)))
        with closing(replay_db):
            require(replay_data == data, "Reversed input changed the export")
        print("PASS: Same accepted output after reordered local replay")

        missed = [label for label, caught in detect_faults(db).items() if not caught]
        require(not missed, f"Faults not detected: {missed}")
        print("PASS: Detected deletion, changed field, substituted ID and extra record")
        print("Local simulation only. No AWS resources used.")


if __name__ == "__main__":
    main()
