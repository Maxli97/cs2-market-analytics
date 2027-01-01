"""Synthetic offline AWS cost fixtures. Never use an owner account snapshot."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from dashboard import ops_cost as cost


NOW = datetime(2026, 12, 31, 19, tzinfo=timezone.utc)
JAN = datetime(2027, 1, 1, tzinfo=timezone.utc)
SAMPLE = dict(month="2026-12", as_of=NOW.isoformat(), budget_actual="13.7500", net="0.00",
              gross="16.00", tax="1", credits="17", basis="gross",
              services={"Demo compute": "12", "Demo disk": "4"})


class CostTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "billing.json"

    def test_schedule_no_setup_or_post_approval_cost_claim(self):
        self.assertIsNone(cost.estimate(cost.START-timedelta(days=5), cost.START))
        self.assertIsNone(cost.estimate(cost.STOP, cost.STOP+timedelta(days=5)))
        model = cost.estimate(cost.START-timedelta(days=6), cost.STOP+timedelta(days=3))
        self.assertEqual(model["active"], 372)
        self.assertEqual(model["end"], cost.STOP)
        self.assertEqual(cost._usd(model["low"]), "$37.46")
        self.assertEqual(cost._usd(model["high"]), "$40.46")
        with self.assertRaises(ValueError):
            cost.estimate(cost.START.replace(tzinfo=None), cost.STOP)

    def test_month_boundary_window_and_overnight_storage(self):
        self.assertEqual(cost.estimate(cost.START, JAN)["active"], 46)
        self.assertEqual(cost.estimate(JAN, cost.STOP)["active"], 326)
        self.assertEqual(cost.estimate(JAN, JAN+timedelta(minutes=90))["active"], Decimal("1.5"))
        overnight = cost.estimate(JAN+timedelta(hours=2), JAN+timedelta(hours=14))
        self.assertEqual(overnight["active"], 0)
        self.assertGreater(overnight["low"], 0)

    def test_thresholds_use_only_gross_budget_actual_and_strict_comparison(self):
        self.assertEqual(cost.usage(dict(net="0", gross="60")), (None, None))
        for actual, crossed in [("0", 0), ("25", 0), ("25.01", 50), ("40", 50),
                                ("40.01", 80), ("50", 80), ("50.01", 100)]:
            self.assertEqual(cost.usage(dict(net="0", budget_actual=actual)),
                             (Decimal(actual)*2, crossed))

    def test_replay_revisions_and_late_import(self):
        first = cost.ingest(self.root, SAMPLE, NOW)
        self.assertEqual(cost.ingest(self.root, dict(SAMPLE, net=0), JAN), first)
        self.assertEqual(first["budget_actual"], "13.75")
        self.assertEqual(first["net"], "0")
        corrected = cost.ingest(self.root, dict(SAMPLE, net="0.05"), NOW)
        late = cost.ingest(self.root, dict(SAMPLE, as_of=(NOW-timedelta(hours=2)).isoformat()), JAN)
        new = cost.ingest(self.root, dict(month="2027-01", as_of=JAN.isoformat(), net="0.50"), JAN)
        self.assertEqual(cost.read(self.root), [new, corrected, first, late])
        self.assertEqual((corrected["revision"], late["revision"], new["revision"]), (2, 3, 1))
        self.assertNotIn("budget_actual", new)

    def test_invalid_data_cannot_replace_private_ledger(self):
        cost.ingest(self.root, SAMPLE, NOW)
        raw = self.path.read_bytes()
        for update in (dict(account="dummy"), dict(services={"buyer@example.org": "3"}),
                       dict(services={"identifier 123456789012": "2"}), dict(services={}),
                       dict(updated_at=(NOW+timedelta(seconds=1)).isoformat()), dict(as_of="2026-12-20"),
                       dict(month="2027-01"), dict(final=True), dict(tax="-0.01"), dict(credits=True),
                       dict(net="nan"), dict(gross="1e2"), dict(services={"Demo": "Infinity"}),
                       dict(basis="invented")):
            with self.subTest(update=update), self.assertRaises(ValueError):
                cost.ingest(self.root, dict(SAMPLE, **update), NOW)
        self.assertEqual(self.path.read_bytes(), raw)

    def test_atomic_failure_contention_and_invalid_existing_data(self):
        cost.ingest(self.root, SAMPLE, NOW)
        raw = self.path.read_bytes()
        with patch.object(cost.os, "replace", side_effect=OSError), self.assertRaises(OSError):
            cost.ingest(self.root, dict(SAMPLE, gross="18"), NOW)
        with cost._writing(self.root), self.assertRaises(FileExistsError):
            cost.ingest(self.root, SAMPLE, NOW)
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertEqual(list(self.root.iterdir()), [self.path])
        self.path.write_text('{"version":1,"version":1,"snapshots":[]}')
        with self.assertRaises(ValueError):
            cost.ingest(self.root, SAMPLE, NOW)

    def test_cli_redacts_data_and_rejects_duplicate_fields(self):
        args = [sys.executable, "-B", "-m", "dashboard.ops_cost", "--root", str(self.root)]
        old = dict(SAMPLE, month="2001-01", as_of="2001-01-02T00:00:00Z")
        result = subprocess.run(args, input=json.dumps(old), text=True, capture_output=True)
        self.assertEqual(result.returncode, 0)
        self.assertNotIn("13.75", result.stdout)
        self.assertEqual(len(cost.read(self.root)), 1)
        invalid = '{"month":"2026-12","as_of":"2026-12-29T18:20:00Z","net":1,"net":"private"}'
        result = subprocess.run(args, input=invalid, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("private", result.stderr)

    def test_bilingual_rollover_and_limited_basis(self):
        for lang in ("zh", "en"):
            view = Mock()
            view.columns.return_value = [Mock() for _ in range(3)]
            view.selectbox.side_effect = lambda label, options, **kw: options[0]
            cost.ingest(self.root, dict(SAMPLE, basis="mixed"), NOW)
            cost.render(view, self.root, JAN + timedelta(days=3), lang,
                        lambda zh, en: zh if lang == "zh" else en)
            self.assertTrue(view.info.called)
            self.assertTrue(view.warning.called)
            self.assertEqual(view.progress.call_args.args[0], 0.275)
            self.assertEqual(view.dataframe.call_count, 2)
            schedule = view.dataframe.call_args.args[0]
            self.assertEqual(len(schedule), 3)
            self.assertIn("12.0", schedule[0].values())
            self.assertIn("326.0", schedule[-1].values())

    def test_no_snapshot_or_unreadable_snapshot_never_implies_zero_spend(self):
        view = Mock()
        t = lambda zh, en: en
        cost.render(view, self.root, NOW, "en", t)
        self.assertTrue(view.info.called)
        self.assertFalse(self.path.exists())
        self.path.write_bytes(b"broken")
        cost.render(view, self.root, NOW, "en", t)
        self.assertTrue(view.warning.called)
        view.progress.assert_not_called()
        view.metric.assert_not_called()
