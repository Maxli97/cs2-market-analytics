"""Local project allocations, simulated clock and temporary ledgers only."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from dashboard.budget import Budget, BudgetUnavailable


class BudgetTests(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "project.sqlite"
        clock = patch("dashboard.budget.time.time", return_value=100)
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.budget = Budget(self.path, 100, 200, 101)

    def test_protects_at_least_ten_percent_and_rejects_oversized_calls(self):
        self.assertEqual(self.budget.remaining(), 90)
        with self.assertRaises(BudgetUnavailable):
            self.budget.reserve(91)
        self.budget.reserve(90)
        self.assertEqual(self.budget.remaining(), 0)
        with self.assertRaises(BudgetUnavailable):
            self.budget.reserve(1)

    def test_confirmed_usage_releases_only_unused_hold(self):
        first = self.budget.reserve(30)
        self.budget.reserve(10)  # Ambiguous network failure never receives a settlement.
        self.assertEqual(self.budget.remaining(), 50)
        reopened = Budget(self.path, "1970-01-01T00:01:40Z", datetime.fromtimestamp(200, timezone.utc), 101)
        reopened.settle(first, 12)
        reopened.settle(first, 12)
        self.assertEqual(reopened.remaining(), 68)
        with self.assertRaises(BudgetUnavailable):
            reopened.settle(first, 0)
        with self.assertRaises(BudgetUnavailable):
            reopened.settle("missing", 1)
        self.assertEqual(self.budget.remaining(), 68)

    def test_overrun_persists_and_disables_grant(self):
        hold = self.budget.reserve(10)
        with self.assertRaises(BudgetUnavailable):
            self.budget.settle(hold, 11)
        self.assertEqual(Budget(self.path, 100, 200, 101).remaining(), 0)
        with self.assertRaises(BudgetUnavailable):
            self.budget.reserve(1)

    def test_modified_grant_cannot_reset_balance(self):
        self.budget.reserve(70)
        self.clock.return_value = 190
        for start, end, amount in ((100, 200, 102), (101, 200, 101), (180, 210, 101)):
            with self.subTest(start=start), self.assertRaises(BudgetUnavailable):
                Budget(self.path, start, end, amount).reserve(1)
        self.assertEqual(self.budget.remaining(), 20)

    def test_expiry_and_explicit_new_grant(self):
        hold = self.budget.reserve(85)
        new = Budget(self.path, 200, 300, 100)
        with self.assertRaises(BudgetUnavailable):
            new.reserve(1)
        self.clock.return_value = 200
        with self.assertRaises(BudgetUnavailable):
            self.budget.reserve(1)
        new.reserve(15)
        with self.assertRaises(BudgetUnavailable):
            new.settle(hold, 0)
        self.budget.settle(hold, 25)
        self.assertEqual(new.remaining(), 75)

    def test_sessions_cannot_both_claim_last_allowance(self):
        def try_reserve(_):
            try:
                return Budget(self.path, 100, 200, 101).reserve(50)
            except BudgetUnavailable:
                return None

        with ThreadPoolExecutor(max_workers=6) as pool:
            reservations = list(pool.map(try_reserve, range(12)))
        self.assertEqual(sum(bool(hold) for hold in reservations), 1)
        self.assertEqual(self.budget.remaining(), 40)

    def test_bad_config_or_missing_usage_fails_closed(self):
        for start, end, amount in ((200, 100, 1), (None, 200, 100), (100, 200, -1),
                                    (100, datetime.now(), 101), (100, 200, 10.5)):
            with self.subTest(start=start), self.assertRaises(BudgetUnavailable):
                Budget(self.path, start, end, amount)
        hold = self.budget.reserve(15)
        for invalid in (None, -1, 1.23, True, "0", 2**63):
            with self.subTest(cost=invalid), self.assertRaises(BudgetUnavailable):
                self.budget.reserve(invalid)
            with self.assertRaises(BudgetUnavailable):
                self.budget.settle(hold, invalid)
        self.assertEqual(self.budget.remaining(), 75)

    def test_volatile_and_broken_ledgers_fail_closed(self):
        for path in (":memory:", "", self.path.parent):
            with self.subTest(path=path), self.assertRaises(BudgetUnavailable):
                Budget(path, 100, 200, 100).reserve(1)
        self.path.write_bytes(b"corrupt")
        with self.assertRaises(BudgetUnavailable):
            self.budget.reserve(1)
