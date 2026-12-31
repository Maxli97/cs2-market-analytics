"""Synthetic local recovery checks. Never touch the deployed databases."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from dashboard.favorites import save_rule
from src import ops_private as private
from src.risk_journal import _SCHEMA


NOW = datetime(2026, 12, 31, 23, 40, tzinfo=timezone.utc)
DAY = timedelta(days=1)


class PrivateBackupTests(TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory()))
        self.ops, self.risk = base / "ops", base / "risk"
        self.ops.mkdir()
        self.risk.mkdir()
        self.usage = self.enterContext(patch("src.ops_private.shutil.disk_usage",
                                            return_value=SimpleNamespace(free=100 * 1024**3)))
        with closing(sqlite3.connect(self.risk / private.JOURNAL)) as db, db:
            db.executescript(_SCHEMA)
            db.execute("INSERT INTO latest VALUES (1,?,?)", (NOW.isoformat(), b"sample"))
        body = b"feed fixture"
        self.digest = hashlib.sha256(body).hexdigest()
        self.raw = self.risk / (self.digest + ".gz")
        self.raw.write_bytes(gzip.compress(body))
        self.feed = dict(version=1, checked=NOW.isoformat(),
                         news={"receipts": [{"sha256": self.digest}]},
                         calendar={"receipts": [{"sha256": self.digest}]})
        self.save_feed()

    def save_feed(self):
        (self.risk / "latest.json").write_text(json.dumps(self.feed), encoding="utf-8")

    def run_backup(self, now=NOW):
        report = private.backup(self.ops, self.risk, now)
        self.assertEqual(report, json.loads((self.ops / "private-status.json").read_bytes()))
        return report

    def test_drill_consistent_online_snapshot_and_allowlist(self):
        save_rule(self.risk, "Private item")
        (self.ops / "billing.json").write_text('{"version":1,"snapshots":[]}', encoding="utf-8")
        for name in ("project-ai.sqlite", "project-ai.key", ".env", "unrelated.gz"):
            (self.risk / name).write_bytes(b"never export")
        with closing(sqlite3.connect(self.risk / private.JOURNAL)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("INSERT INTO checks VALUES ('slot','now',10,3,1)")
            db.commit()
            db.execute("INSERT INTO checks VALUES ('ignored','later',10,2,1)")
            report = self.run_backup()
            self.assertEqual(db.execute("SELECT count(*) FROM checks").fetchone(), (2,))
        self.assertEqual((report["state"], report["sqlite"], report["receipts"]), ("ok", 2, 1))
        self.assertTrue(report["favorites"] and report["billing"])
        self.assertNotIn("Private item", json.dumps(report))
        archive = self.ops / "private" / "a.zip"
        self.assertEqual(hashlib.sha256(archive.read_bytes()).hexdigest(), report["sha256"])
        with ZipFile(archive) as z:
            self.assertEqual(set(z.namelist()), {"manifest.json", "latest.json", private.JOURNAL,
                                                 private.PREFS, self.raw.name, "billing.json"})
            counts = json.loads(z.read("manifest.json"))["counts"]
            self.assertEqual(counts[private.JOURNAL]["checks"], 1)
            self.assertEqual(counts[private.PREFS]["favorites"], 1)

    def test_optional_state_and_daily_recheck_rotation(self):
        first = self.run_backup()
        self.assertFalse(first["favorites"] or first["billing"])
        self.assertEqual(first["sqlite"], 1)
        with patch.object(private, "_snapshot", side_effect=AssertionError):
            self.assertEqual(self.run_backup(NOW + timedelta(minutes=5))["sha256"], first["sha256"])
        self.assertEqual(self.run_backup(NOW + DAY)["slot"], "b")
        (self.ops / "private" / "foreign.txt").write_text("untouched", encoding="utf-8")
        final = self.run_backup(NOW + DAY * 2)
        self.assertEqual(final["slot"], "a")
        self.assertNotEqual(first["sha256"], final["sha256"])
        self.assertEqual({p.name for p in (self.ops / "private").iterdir()}, {"a.zip", "b.zip", "foreign.txt"})

    def test_low_disk_preserves_last_success_and_retries(self):
        first = self.run_backup()
        self.usage.return_value.free = private.RESERVE
        failed = self.run_backup(NOW + DAY)
        self.assertEqual(failed["error"], "low_disk")
        self.assertEqual(failed["last_success"], first["last_success"])
        self.assertFalse((self.ops / "private" / "b.zip").exists())
        self.usage.return_value.free *= 2
        self.assertEqual(self.run_backup(NOW + DAY)["slot"], "b")

    def test_failure_during_restore_cannot_publish_or_destroy_good_copy(self):
        first = self.run_backup()
        with patch.object(private, "_drill", side_effect=OSError("secret detail")):
            report = self.run_backup(NOW + DAY)
        self.assertEqual(report["state"], "error")
        self.assertNotIn("secret detail", json.dumps(report))
        self.assertEqual(report["sha256"], first["sha256"])
        self.assertEqual([p.name for p in (self.ops / "private").iterdir()], ["a.zip"])

    def test_damaged_feed_and_path_traversal_rejected(self):
        self.raw.write_bytes(gzip.compress(b"wrong body"))
        self.assertEqual(self.run_backup()["error"], "invalid_receipt")
        self.feed["news"]["receipts"][0]["sha256"] = "../bad"
        self.save_feed()
        self.assertEqual(self.run_backup()["error"], "invalid_receipt")
        self.assertFalse((self.ops / "private" / "a.zip").exists())

    def test_rechecks_detect_archive_corruption(self):
        self.run_backup()
        (self.ops / "private" / "a.zip").write_bytes(b"not a verified archive")
        self.assertEqual(self.run_backup()["error"], "checksum")

    def test_existing_unrecognized_file_is_never_replaced(self):
        first = self.run_backup()
        unknown = self.ops / "private" / "b.zip"
        with ZipFile(unknown, "x") as z:
            z.writestr("existing", b"keep this")
        failed = self.run_backup(NOW + DAY)
        self.assertEqual(failed["error"], "slot_conflict")
        self.assertEqual(failed["last_success"], first["last_success"])
        with ZipFile(unknown) as z:
            self.assertEqual(z.read("existing"), b"keep this")

    def test_journal_disagreement_and_missing_journal(self):
        self.feed["checked"] = (NOW - DAY).isoformat()
        self.save_feed()
        self.assertEqual(self.run_backup()["error"], "report_mismatch")
        (self.risk / private.JOURNAL).unlink()
        self.assertEqual(self.run_backup()["error"], "missing_journal")

    def test_time_and_directory_guards(self):
        with self.assertRaises(ValueError):
            self.run_backup(NOW.replace(tzinfo=None))
        with self.assertRaises(ValueError):
            private.backup(self.risk, self.risk, NOW)
        self.run_backup()
        self.assertEqual(self.run_backup(NOW - DAY)["error"], "invalid_time")
