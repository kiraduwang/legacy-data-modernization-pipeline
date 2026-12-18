"""Generate a local 10,000-row sample_batch.txt for live AWS S3 upload testing."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.synthetic_batch import build_synthetic_cases, serialize_cases  # noqa: E402


def main() -> None:
    out_path = ROOT / "sample_batch.txt"
    out_path.write_bytes(serialize_cases(build_synthetic_cases()))
    print(f"Wrote {out_path} ({out_path.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
