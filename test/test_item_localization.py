import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from dashboard import item_names
from dashboard.sql_tools import ReadOnlyTools
from src.item_localization import ItemNames, REVISION, read_source


class ItemLocalizationTests(unittest.TestCase):
    def setUp(self):
        source = {
            "weapon": "Example", "paint": "Finish", "sfui_invtooltip_wear_amount_0": "Grade",
            "tournament": "Souvenir", "ItemNameWithQualityFormat": "%s1 %s2%s3",
            "missing": "No token", "kit": "Test",
        }
        target = {"weapon": "甲", "paint": "乙", "sfui_invtooltip_wear_amount_0": "丙",
                  "tournament": "丁", "ItemNameWithQualityFormat": "%s2%s3（%s1）",
                  "kit": "戊"}
        definitions = {"prefabs": {"example": {"item_name": "#Weapon"}},
                       "items": {"1": {"name": "gun", "prefab": "example"},
                                 "2": {"name": "other", "item_name": "#missing"}},
                       "paint_kits": {"1": {"name": "paint", "description_tag": "#PAINT"}},
                       "sticker_kits": {}, "music_definitions": {}, "keychain_definitions": {},
                       "highlight_reels": {}}
        self.tokens = ItemNames(source, target, definitions)
        self.addCleanup(item_names._catalog.cache_clear)

    def test_quality_template_uses_only_matching_tokens(self):
        self.assertEqual(self.tokens.resolve("Souvenir Example | Finish (Grade)"), "甲（丁） | 乙 (丙)")
        self.assertIsNone(self.tokens.resolve("No token"))
        self.assertIsNone(self.tokens.resolve("Example | Finish (Other)"))
        self.assertIsNone(self.tokens.resolve("Example | missing (Grade)"))

    def test_ambiguous_finish_has_no_guess(self):
        self.tokens.groups["paint"]["finish"].add("X")
        self.assertIsNone(self.tokens.resolve("Example | Finish (Grade)"))

    def test_reject_unpinned_data(self):
        with TemporaryDirectory() as folder:
            (Path(folder) / "csgo_schinese.json").write_bytes(b"{}")
            with self.assertRaises(ValueError):
                read_source("csgo_schinese.json", folder)

    def test_colliding_labels_keep_two_keys_and_filter_missing_items(self):
        with TemporaryDirectory() as folder, patch.object(item_names, "ALIAS_FILE", Path(folder) / "x"):
            names = {"A": "甲乙", "B": "甲乙", "C": "甲乙丙"}
            item_names.ALIAS_FILE.write_text(json.dumps(dict(revision=REVISION, names=names)))
            tools = Mock()
            tools.search_items.return_value = []
            tools.match_names.return_value = ["A", "B"]
            self.assertEqual(item_names.search_items(tools, "甲乙", "zh"), ["A", "B"])
            self.assertEqual(item_names.item_label("A", "en"), "A")
            self.assertEqual(item_names.item_label("B", "zh"), "甲乙 · B")
            self.assertEqual(item_names.item_label("unknown", "zh"), "unknown")

    def test_alias_candidates_are_bound_and_limited(self):
        tools = ReadOnlyTools()
        tools._query = Mock(return_value=[])
        sample = "CS2' OR 1=1 --"
        tools.match_names([sample])
        query, params = tools._query.call_args.args
        self.assertNotIn(sample, query)
        self.assertIn("LIMIT 50", query)
        self.assertEqual(params, ([sample],))
        with self.assertRaises(ValueError):
            tools.match_names(["A"] * 51)
