from decimal import Decimal
import unittest
from unittest.mock import MagicMock, patch

from src.load_openskin import COLUMNS, copy_values, load_stage


class LoaderValidationTests(unittest.TestCase):
    def setUp(self):
        self.manifest = {"batch_id": "a"*64, "raw_sha256": "b"*64,
                         "transform_version": "1", "observed_at": None, "collection_hour": None}
        self.row = {**self.manifest, "market_hash_name": "StatTrak\u2122 Item", "market_code": "csfloat",
                    "market_state": "present", "ask": "0.1234567890123456789", "ask_state": "positive",
                    "bid": "0", "bid_state": "zero", "native_ask": None, "native_ask_state": "missing",
                    "native_bid": None, "native_bid_state": "null", "currency": "USD",
                    "source_updated_at": "2026-01-01T00:00:00Z", "observation_provenance": "unknown"}

    def test_exact_decimal_and_old_source_timestamp(self):
        values = dict(zip(COLUMNS, copy_values(self.row, self.manifest)))
        self.assertEqual(values["ask"], Decimal("0.1234567890123456789"))
        self.assertEqual(values["bid"], Decimal(0))
        self.assertEqual(values["source_updated_at"].year, 2026)
        self.assertEqual(values["market_hash_name"], self.row["market_hash_name"])

    def test_lineage_mismatch(self):
        with self.assertRaises(ValueError):
            copy_values({**self.row, "batch_id": "wrong"}, self.manifest)

    def test_missing_null_zero_not_interchangeable(self):
        for value,state in ((None,"positive"),("0","null"),("-1","positive"),("1","zero")):
            with self.assertRaises(ValueError):
                copy_values({**self.row,"ask":value,"ask_state":state}, self.manifest)

    def test_nonnumeric_nonfinite_and_boolean_rejected(self):
        for value in (True,1.5,"NaN","Infinity","bad"):
            with self.assertRaises(ValueError):
                copy_values({**self.row,"ask":value}, self.manifest)

    def test_unsupported_market_and_currency_type(self):
        for changes in ({"market_code":"other"},{"currency":123},{"market_hash_name":""}):
            with self.assertRaises(ValueError):
                copy_values({**self.row,**changes}, self.manifest)

    def test_published_retry_skips_copy_inside_transaction(self):
        manifest = {**self.manifest,"row_count":5,"rows_sha256":"c"*64}
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (manifest["rows_sha256"],"published",manifest["raw_sha256"],"1")
        with patch("src.load_openskin.verify_stage",return_value=manifest):
            self.assertTrue(load_stage("unused",connection)["skipped"])
        cursor.copy.assert_not_called()
        connection.transaction.return_value.__exit__.assert_called_once_with(None,None,None)

    def test_conflicting_retry_exits_transaction_with_error(self):
        manifest = {**self.manifest,"row_count":5,"rows_sha256":"c"*64}
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = ("different","published",manifest["raw_sha256"],"1")
        with patch("src.load_openskin.verify_stage",return_value=manifest):
            with self.assertRaises(ValueError):
                load_stage("unused",connection)
        cursor.copy.assert_not_called()
        self.assertIs(connection.transaction.return_value.__exit__.call_args.args[0],ValueError)
