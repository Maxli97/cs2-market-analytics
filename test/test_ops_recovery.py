"""Offline recovery tests. No server, user accounts, database writes or real CLI."""
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch
import json
import signal
import subprocess

from src import ops_recovery as recovery


class RecoveryTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        (self.root / "archives").mkdir()
        self.connect = self.enterContext(patch.object(recovery, "_connect"))
        self.db = self.connect.return_value.__enter__.return_value
        self.process = self.enterContext(patch.object(recovery.subprocess, "Popen"))
        self.command = self.enterContext(patch.object(recovery.subprocess, "run"))
        self.run = self.enterContext(patch.object(recovery, "_run"))
        self.disk = self.enterContext(patch.object(recovery.shutil, "disk_usage"))
        self.disk.return_value.free = 100 * recovery.GIB
        self.enterContext(patch.object(recovery.os, "fchmod", create=True))
        self.facts = dict(tables={t: 5 for t in recovery.MANDATORY}, receipts="ab" * 32,
                          latest="2026-12-31T23:42:00+00:00")
        self.path = recovery._slot(self.root, "a")
        self.path.write_bytes(b"saved archive")
        self.receipt = dict(slot="a", bytes=self.path.stat().st_size,
                            sha256=recovery._sha(self.path), database_bytes=recovery.GIB, **self.facts)
        self.path.with_suffix(".json").write_text(json.dumps(self.receipt))

    def test_damaged_or_substituted_archive_never_reaches_scratch(self):
        for variant in (dict(self.receipt, slot="../live"), dict(self.receipt, slot="b"),
                        dict(self.receipt, bytes=4), dict(self.receipt, receipts="cd" * 32)):
            with self.subTest(slot=variant["slot"]), self.assertRaises(ValueError):
                recovery.drill(self.root, variant)
        self.path.write_bytes(b"wrong archive")  # Same length, different content.
        self.assertEqual(self.path.stat().st_size, self.receipt["bytes"])
        with self.assertRaises(ValueError):
            recovery.drill(self.root, self.receipt)
        self.run.assert_not_called()
        self.process.assert_not_called()

    def test_rotation_rejects_unknown_paths_and_requires_valid_inactive_slot(self):
        with self.assertRaises(ValueError):
            recovery._check_rotation(self.path, {})
        other = recovery._slot(self.root, "b")
        other.write_bytes(b"unrelated")
        with self.assertRaises(ValueError):
            recovery.backup(self.root, self.receipt)
        self.assertEqual(other.read_bytes(), b"unrelated")
        old = dict(slot="b", bytes=other.stat().st_size, sha256=recovery._sha(other),
                   tables={name: 1 for name in recovery.MANDATORY})
        other.with_suffix(".json").write_text(json.dumps(old))
        recovery._check_rotation(other, self.receipt)
        other.write_bytes(b"corrupted")
        with self.assertRaises(ValueError):
            recovery._check_rotation(other, self.receipt)
        self.connect.assert_not_called()

    def test_size_limits_before_copy_or_local_restore(self):
        floor = recovery.RESERVE + 2 * recovery.GIB
        for drill, size, estimate in ((False, 300, 100), (True, 300, 600)):
            with self.assertRaises(OSError):
                recovery._space(size, floor + estimate - 1, drill=drill)
            self.assertEqual(recovery._space(size, floor + estimate, drill=drill), estimate)
        with self.assertRaises(OSError):
            recovery._space(0, 300*recovery.GIB)
        self.disk.return_value.free = floor
        self.db.execute.return_value.fetchone.return_value = ("snapshot", recovery.GIB)
        with self.assertRaises(OSError):
            recovery.backup(self.root, self.receipt)
        with self.assertRaises(OSError):
            recovery.drill(self.root, self.receipt)
        self.run.assert_not_called()
        self.process.assert_not_called()

    def test_backup_uses_exported_snapshot_and_keeps_previous_slot(self):
        self.db.execute.return_value.fetchone.return_value = ("exported", recovery.GIB)

        def command(args, timeout, **kwargs):
            if args[0].name == "pg_dump":
                args[args.index("-f")+1].write_bytes(b"new archive")

        self.run.side_effect = command
        with patch.object(recovery, "_manifest", return_value=self.facts):
            result = recovery.backup(self.root, self.receipt)
        self.assertIn("REPEATABLE READ, READ ONLY", self.db.execute.call_args_list[0].args[0])
        dump, inspect = self.run.call_args_list
        args = dump.args[0]
        self.assertEqual(args[args.index("--snapshot")+1], "exported")
        self.assertEqual(args[-1], "cs2")
        self.assertIn("--no-acl", args)
        self.assertGreater(dump.kwargs["cap"], 0)
        self.assertEqual(inspect.args[0][1], "--list")
        self.assertEqual(result["slot"], "b")
        archive = recovery._slot(self.root, "b")
        self.assertEqual(result["sha256"], recovery._sha(archive))
        self.assertEqual(result, recovery._read(archive.with_suffix(".json")))
        self.assertEqual(self.path.read_bytes(), b"saved archive")

    def test_failed_archive_inspection_preserves_previous_backup(self):
        self.db.execute.return_value.fetchone.return_value = ("snapshot", recovery.GIB)
        self.run.side_effect = [None, subprocess.CalledProcessError(1, "pg_restore")]
        with patch.object(recovery, "_manifest", return_value=self.facts), self.assertRaises(subprocess.CalledProcessError):
            recovery.backup(self.root, self.receipt)
        self.assertEqual(self.path.read_bytes(), b"saved archive")
        self.assertFalse(recovery._slot(self.root, "b").exists())

    def test_wrong_data_directory_or_tcp_listener_stops_before_restore(self):
        proc = self.process.return_value
        proc.poll.return_value = None
        self.command.return_value.returncode = 0
        wrong = self.root / "unexpected"
        for listener in ("", "*"):
            self.run.reset_mock()
            self.process.reset_mock()
            self.db.execute.return_value.fetchone.side_effect = lambda: (
                self.connect.call_args.args[0] / "pgdata" if listener else wrong, listener)
            with patch.object(Path, "is_socket", return_value=True), self.assertRaises(PermissionError):
                recovery.drill(self.root, self.receipt)
            self.assertEqual([c.args[0][0].name for c in self.run.call_args_list], ["initdb"])
            pg_args = self.process.call_args.args[0]
            self.assertIn("listen_addresses=", pg_args)
            self.assertIn("--auth-host=reject", self.run.call_args.args[0])
            self.assertNotEqual(pg_args[pg_args.index("-k")+1], recovery.SOCKET)
            self.assertNotIn("PGPASSWORD", self.process.call_args.kwargs["env"])
            proc.send_signal.assert_called_once_with(signal.SIGINT)
            self.assertFalse(self.connect.call_args.args[0].exists())
        self.assertTrue(self.path.exists())

    def test_restore_has_isolated_port_socket_and_database_no_clean_or_drop(self):
        folder = self.root / "fake-socket"
        self.db.execute.return_value.fetchone.return_value = (1,)
        with patch.object(recovery, "_scratch", return_value=nullcontext(folder)), \
                patch.object(recovery, "_manifest", return_value=self.facts):
            report = recovery.drill(self.root, self.receipt)
        self.assertEqual(report["rows"], 5 * len(recovery.MANDATORY))
        self.assertEqual(report["sha256"], self.receipt["sha256"])
        commands = [call.args[0] for call in self.run.call_args_list]
        self.assertEqual([cmd[0].name for cmd in commands], ["createdb", "pg_restore"])
        for cmd in commands:
            self.assertEqual(cmd[cmd.index("-h")+1], folder)
            self.assertEqual(cmd[cmd.index("-p")+1], str(recovery.PORT))
            self.assertNotEqual(recovery.PORT, 5432)
            self.assertIn("cs2_drill", cmd)
            for unsafe in ("cs2", recovery.SOCKET, "--clean", "--create", "5432"):
                self.assertNotIn(unsafe, cmd)
        self.assertIn("--exit-on-error", commands[-1])
        self.connect.assert_called_once_with(folder, recovery.PORT, "cs2_drill")
        self.assertIn("marts.market_prices", self.db.execute.call_args.args[0])

    def test_bad_counts_receipts_clock_or_empty_view_never_pass(self):
        self.db.execute.return_value.fetchone.return_value = None
        for mismatch in (dict(tables={}), dict(receipts="wrong"), dict(latest=None), {}):
            with patch.object(recovery, "_scratch", return_value=nullcontext(self.root / "fake")), \
                    patch.object(recovery, "_manifest", return_value=dict(self.facts, **mismatch)), \
                    self.assertRaises(ValueError):
                recovery.drill(self.root, self.receipt)

    def test_gate_rejects_non_readonly_or_unrecognized_database(self):
        sql_stub = SimpleNamespace(sql=MagicMock())
        with patch.dict("sys.modules", {"psycopg": sql_stub}):
            self.db.execute.return_value.fetchone.return_value = ("off",)
            with self.assertRaises(PermissionError):
                recovery._manifest(self.db)
            self.db.execute.return_value.fetchone.return_value = ("on",)
            self.db.execute.return_value.fetchall.return_value = [("core", "dim_item")]
            with self.assertRaises(ValueError):
                recovery._manifest(self.db)
            sql_stub.sql.SQL.assert_not_called()
