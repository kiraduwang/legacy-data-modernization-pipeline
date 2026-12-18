"""Write a 10,000-row sample_batch.txt for live AWS S3 upload testing.

Run from the repo root: python3 -m scripts.generate_sample_batch
"""

from pathlib import Path

from src.synthetic_batch import build_synthetic_cases, serialize_cases

OUTPUT_PATH = Path(__file__).resolve().parent.parent / "sample_batch.txt"


def main() -> None:
    size = OUTPUT_PATH.write_bytes(serialize_cases(build_synthetic_cases()))
    print(f"Wrote {OUTPUT_PATH} ({size} bytes)")


if __name__ == "__main__":
    main()
