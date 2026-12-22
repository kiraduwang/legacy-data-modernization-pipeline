# File Layout and Reconciliation Specification

## 1. Input Format
- Encoding: strict 7-bit ASCII
- Line length: exactly 21 numeric digits (excluding optional `\r\n` or `\n`)
- Fields:
  - Bytes `0..7`: `id` (8-digit zero-padded string)
  - Bytes `8..15`: `day` (`YYYYMMDD`, must be a valid calendar date including leap days)
  - Bytes `16..20`: `route` (5-digit zero-padded string)

## 2. Rejection Rules
- `invalid`: non-ASCII bytes, wrong length, non-digit character, or invalid calendar date (e.g., `20230229`).
- `conflict`: any `id` among structurally valid rows appearing with more than one distinct `day` or `route`. All lines for that `id` are rejected.
- `duplicate`: identical repeated rows for a non-conflicting `id`. The first line (`MIN(line)`) is kept; later copies are rejected.

## 3. SQLite Schema
- `stage(line INTEGER PRIMARY KEY, id TEXT, day TEXT, route TEXT)`
- `rejects(line INTEGER PRIMARY KEY, reason TEXT)`
- `exported(id TEXT PRIMARY KEY, day TEXT, route TEXT)`
- Views: `conflicts`, `accepted`

## 4. Reconciliation Contract
Before any output CSV is written to S3 `processed/`, both set differences must return zero rows:
- `SELECT * FROM accepted EXCEPT SELECT * FROM exported`
- `SELECT * FROM exported EXCEPT SELECT * FROM accepted`
