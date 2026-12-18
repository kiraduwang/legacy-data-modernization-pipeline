"""Generate a local 10,000-row sample_batch.txt for live AWS S3 upload testing."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from verify_migration import build_synthetic_cases  # noqa: E402


def serialize_cases(cases: list[bytes]) -> bytes:
    """Ensure every line is newline-terminated when written to a flat batch file."""
    return b"".join(row if row.endswith(b"\n") else row + b"\n" for row in cases)


def main() -> None:
    out_path = ROOT / "sample_batch.txt"
    out_path.write_bytes(serialize_cases(build_synthetic_cases()))
    print(f"Wrote {out_path} ({out_path.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
