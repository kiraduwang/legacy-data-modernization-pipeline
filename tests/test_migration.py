import unittest

from src.migration import migrate, reconciles
from src.synthetic_batch import build_synthetic_cases, detect_faults


class TestMigration(unittest.TestCase):
    def setUp(self):
        self.cases = build_synthetic_cases()

    def migrate(self, rows, **kwargs):
        """Run migrate() and close its database when the test ends."""
        db, counts, csv_data = migrate(rows, **kwargs)
        self.addCleanup(db.close)
        return db, counts, csv_data

    def test_synthetic_batch_counts_and_reconciliation(self):
        db, counts, _ = self.migrate(self.cases)
        self.assertEqual(
            counts,
            {"invalid": 4, "conflict": 2, "duplicate": 1, "accepted": 9993},
        )
        self.assertTrue(reconciles(db))

    def test_leap_day_and_leading_zeros(self):
        rows = [
            b"000000072024022900042\r\n",
            b"000000082023022900042\r\n",
        ]
        db, counts, csv_data = self.migrate(rows)
        self.assertEqual(counts, {"invalid": 1, "accepted": 1})
        self.assertEqual(csv_data.strip(), "00000007,2024-02-29,00042")
        self.assertTrue(reconciles(db))

    def test_only_lf_and_crlf_line_endings_are_valid(self):
        row = b"000000072024022900042"
        for ending in (b"", b"\n", b"\r\n"):
            with self.subTest(ending=ending):
                _, counts, _ = self.migrate([row + ending])
                self.assertEqual(counts["accepted"], 1)
        for ending in (b"\r", b"\r\r\n", b"\n\n", b"\n\r\n"):
            with self.subTest(ending=ending):
                _, counts, _ = self.migrate([row + ending])
                self.assertEqual(counts, {"invalid": 1, "accepted": 0})

    def test_empty_and_all_invalid_batches(self):
        db, counts, csv_data = self.migrate([])
        self.assertEqual(counts, {"accepted": 0})
        self.assertEqual(csv_data, "")
        self.assertTrue(reconciles(db))

        db2, counts2, csv_data2 = self.migrate([b"bad\n", b"\xff" * 21])
        self.assertEqual(counts2, {"invalid": 2, "accepted": 0})
        self.assertEqual(csv_data2, "")
        self.assertTrue(reconciles(db2))

    def test_conflict_precedence_date_only_and_three_way_conflicts(self):
        rows = [
            # Three-way conflict (includes a duplicate of one conflicting row): all 3 rejected
            b"000000102024022900001\n",
            b"000000102024022900001\n",
            b"000000102024022900002\n",
            # Date-only conflict (same route, different dates): both rejected
            b"000000202024022800005\n",
            b"000000202024022900005\n",
        ]
        db, counts, csv_data = self.migrate(rows)
        self.assertEqual(counts, {"conflict": 5, "accepted": 0})
        self.assertEqual(csv_data, "")
        self.assertTrue(reconciles(db))

    def test_enforces_max_row_limit(self):
        with self.assertRaises(ValueError):
            self.migrate([b"\n"] * 6, max_rows=5)

    def test_order_independence(self):
        _, _, forward = self.migrate(self.cases)
        _, _, reversed_out = self.migrate(list(reversed(self.cases)))
        self.assertEqual(forward, reversed_out)

    def test_fault_injection_detected(self):
        db, _, _ = self.migrate(self.cases)
        self.assertEqual(
            detect_faults(db),
            {"deletion": True, "mutated_route": True, "substituted_id": True, "extra_record": True},
        )
        self.assertTrue(reconciles(db), "Faults must be undone after the check")

    def test_fault_injection_requires_reconciled_baseline(self):
        db, _, _ = self.migrate(self.cases)
        db.execute("DELETE FROM exported WHERE id='00000000'")
        with self.assertRaises(ValueError):
            detect_faults(db)


if __name__ == "__main__":
    unittest.main()
