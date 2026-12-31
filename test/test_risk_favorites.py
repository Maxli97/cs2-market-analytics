"""Exercise private preference persistence without the production state directory."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import TestCase
from unittest.mock import patch

from dashboard.favorites import MAX_RULES, list_rules, remove_rule, save_rule


ITEM = "StatTrak™ AK-47 | Redline (Field-Tested)"


class FavoritesTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())) / "private # 100% 自选"
        self.path = self.root / "preferences" / "favorites.sqlite3"

    def test_no_initialization_on_read_or_missing_edit(self):
        self.assertEqual(list_rules(self.root), [])
        with self.assertRaises(ValueError):
            save_rule(self.root, ITEM, expected="a" * 32)
        with self.assertRaises(ValueError):
            remove_rule(self.root, ITEM, "a" * 32)
        self.assertFalse(self.root.exists())

    def test_restart_and_read_only_uri(self):
        created = save_rule(self.root, ITEM)
        self.assertTrue(self.path.is_file())
        self.assertEqual(datetime.fromisoformat(created["updated_at"]).utcoffset(), timedelta(0))
        self.assertEqual(created, dict(item=ITEM, window="24h", threshold=10, direction="both",
                                       cooldown=24, enabled=True, revision=created["revision"],
                                       updated_at=created["updated_at"]))
        original = sqlite3.connect

        def verify(path, **kwargs):
            db = original(path, **kwargs)
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("CREATE TABLE writable(x)")
            return db

        with patch("dashboard.favorites.sqlite3.connect", side_effect=verify):
            self.assertEqual(list_rules(Path(str(self.root))), [created])
        self.assertIs(list_rules(self.root)[0]["enabled"], True)

    def test_exact_names_and_parameter_binding(self):
        names = (ITEM, ITEM.lower(), "★ Hand Wraps | Leather (Field-Tested)",
                 "Sticker | l'Art; DROP TABLE favorites;--", "Souvenir Charm | Won\x92t go quietly")
        for name in names:
            save_rule(self.root, name)
        self.assertEqual([r["item"] for r in list_rules(self.root)], sorted(names))

    def test_corrupt_change_metadata_does_not_silently_reset_a_rule(self):
        original = save_rule(self.root, ITEM)
        for revision, updated in (("broken", original["updated_at"]), (original["revision"], "2026-01-01")):
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("UPDATE favorites SET revision=?, updated_at=?", (revision, updated))
            with self.assertRaises(ValueError):
                list_rules(self.root)

    def test_stale_updates_and_recreation(self):
        first = save_rule(self.root, ITEM)
        self.assertEqual(save_rule(self.root, ITEM, expected=first["revision"]), first)
        second = save_rule(self.root, ITEM, expected=first["revision"], enabled=False,
                           window="6h", threshold=1, cooldown=168, direction="up")
        self.assertNotEqual(first["revision"], second["revision"])
        self.assertEqual([second], list_rules(self.root))
        for expected in (None, first["revision"], "", True, 4):
            with self.assertRaises(ValueError):
                remove_rule(self.root, ITEM, expected)
            with self.assertRaises(ValueError):
                save_rule(self.root, ITEM, expected=expected)
        remove_rule(self.root, ITEM, second["revision"])
        self.assertEqual([], list_rules(self.root))
        third = save_rule(self.root, ITEM, threshold=100, cooldown=1, direction="down")
        self.assertNotIn(third["revision"], (first["revision"], second["revision"]))
        with self.assertRaises(ValueError):
            remove_rule(self.root, ITEM, second["revision"])
        self.assertEqual([third], list_rules(self.root))

    def test_invalid_fields_rejected_before_creating_files(self):
        for name in (None, 1, "", " ", " AK", "AK ", "A\nK", "A\0K", "x" * 301, "\ud800"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                save_rule(self.root, name)
        for field, values in {
            "window": ["1d", None, [], 6],
            "direction": ["UP", "", None, {}],
            "threshold": [0, 101, True, 5.0, "5", None],
            "cooldown": [0, 169, False, 1.0, None, "6"],
            "enabled": [0, 1, None, "true"],
        }.items():
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    save_rule(self.root, ITEM, **{field: value})
        self.assertFalse(self.root.exists())

    def race(self, *operations):
        barrier = Barrier(len(operations))

        def attempt(operation):
            barrier.wait(timeout=5)
            try:
                return operation()
            except ValueError:
                return "conflict"

        with ThreadPoolExecutor(max_workers=len(operations)) as pool:
            results = list(pool.map(attempt, operations))
        self.assertEqual(results.count("conflict"), 1)
        return next(result for result in results if result != "conflict")

    def test_two_tabs_create_and_update_without_overwrite(self):
        first = self.race(lambda: save_rule(self.root, ITEM, threshold=5),
                          lambda: save_rule(self.root, ITEM, threshold=12))
        self.assertEqual([first], list_rules(self.root))
        revision = first["revision"]
        edited = self.race(lambda: save_rule(self.root, ITEM, threshold=15, expected=revision),
                           lambda: save_rule(self.root, ITEM, threshold=20, expected=revision))
        self.assertEqual([edited], list_rules(self.root))

    def test_last_slot_reserved_atomically_and_existing_items_editable_at_capacity(self):
        first = save_rule(self.root, ITEM)
        for i in range(MAX_RULES - 2):
            save_rule(self.root, f"Variant {i}", enabled=False)
        winner = self.race(lambda: save_rule(self.root, "A"), lambda: save_rule(self.root, "B"))
        with self.assertRaises(ValueError):
            save_rule(self.root, "C")
        edited = save_rule(self.root, ITEM, enabled=False, expected=first["revision"])
        self.assertEqual(len(list_rules(self.root)), MAX_RULES)
        remove_rule(self.root, winner["item"], winner["revision"])
        self.assertIn(edited, list_rules(self.root))
        self.assertEqual(len(list_rules(self.root)), MAX_RULES - 1)
