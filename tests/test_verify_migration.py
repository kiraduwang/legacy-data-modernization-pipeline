import unittest

from verify_migration import build_synthetic_cases, migrate, reconciles


class TestVerifyMigration(unittest.TestCase):
    def setUp(self):
        self.cases = build_synthetic_cases()

    def migrate(self, rows):
        """Run migrate() and close its database when the test ends."""
        db, counts, csv_data = migrate(rows)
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

    def test_order_independence(self):
        _, _, forward = self.migrate(self.cases)
        _, _, reversed_out = self.migrate(list(reversed(self.cases)))
        self.assertEqual(forward, reversed_out)

    def test_fault_injection_detected(self):
        db, _, _ = self.migrate(self.cases)
        faults = [
            "DELETE FROM exported WHERE id='00000000'",
            "UPDATE exported SET route='55555' WHERE id='00000000'",
            "UPDATE exported SET id='99999999' WHERE id='00000000'",
            "INSERT INTO exported VALUES('88888888','2024-02-29','00001')",
        ]
        for sql in faults:
            with self.subTest(fault=sql):
                db.execute("SAVEPOINT fault")
                db.execute(sql)
                self.assertFalse(reconciles(db))
                db.execute("ROLLBACK TO fault")
                db.execute("RELEASE fault")


if __name__ == "__main__":
    unittest.main()
