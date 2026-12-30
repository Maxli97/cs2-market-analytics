import csv
import io
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from src.export_hourly_daily import export, _safe_name
from test.test_audit_hourly_daily import CATALOG, FIRST, LAST, ITEM, SECOND, _fixture


class ExportTests(TestCase):
    def test_archive_has_coverage_provenance_daily_values_and_no_hourly_files(self):
        names = [ITEM, SECOND, "Empty"]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "history.zip"
            _fixture(root, names)
            with patch("src.audit_hourly_daily.load_catalog", return_value=[{"name": n} for n in names]), \
                    patch("src.export_hourly_daily.MAX_ROWS", 2):
                summary = export(CATALOG, FIRST, LAST, root, target)
                with self.assertRaises(FileExistsError):
                    export(CATALOG, FIRST, LAST, root, target)
            self.assertEqual(summary["totals"]["daily_rows"], 11)
            with ZipFile(target) as data:
                def read(name):
                    rows = data.read(name).decode("utf-8-sig")
                    return list(csv.reader(io.StringIO(rows)))[1:]
                self.assertEqual(len(read("03_来源批次.csv")), 5)
                self.assertEqual(len(read("02_每日覆盖.csv")), 15)
                self.assertIn(["Empty", "0", "0", "0", "0", "0"], read("01_商品覆盖.csv"))
                steam = read("Steam-01.csv") + read("Steam-02.csv")
                self.assertEqual(len(steam), 3)
                first = next(row for row in steam if row[1] == FIRST.isoformat())
                self.assertEqual(first[:8], [ITEM, "2020-01-01", "3", "3", "4", "5", "4", "5"])
                self.assertEqual(first[-1], "steam-00000")
                missing = next(row for row in steam if row[1] == "2020-01-02")
                self.assertEqual(missing[4:9], [""] * 5)
                self.assertTrue(all(name.endswith((".csv", ".txt")) for name in data.namelist()))
                self.assertIsNone(data.testzip())

    def test_unsafe_spreadsheet_cells_are_blocked_without_renaming(self):
        for name in ("=bad", " +bad", "-bad", "@bad", "test\r\n"):
            with self.assertRaises(ValueError):
                _safe_name(name)
        self.assertEqual(_safe_name(ITEM), ITEM)
