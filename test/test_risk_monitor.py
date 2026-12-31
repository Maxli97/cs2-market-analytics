from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
import gzip

from dashboard.risk_links import associate, examples, item_tags, overlaps, related
from dashboard.risk_ui import _status
from src import risk_monitor as risk
from test.test_risk_calendar import IEM, page
from test.test_risk_valve import SALE, channel, post


NOW = datetime(2026, 12, 17, 14, tzinfo=timezone.utc)
DAY = timedelta(days=1)
ITEM = "Sticker | FURIA | Singapore 2026"


class RiskIntegration(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.tools = Mock()
        self.tools._query.return_value = []
        self.feed = channel(post(SALE))
        self.fetch = Mock(side_effect=lambda url: page(IEM) if url in risk.risk_calendar.URLS else self.feed)

    def run_at(self, now=NOW):
        return risk.refresh(self.root, self.tools, now, self.fetch)

    def test_idempotent_recheck_keeps_publication_first_seen_and_digests(self):
        doc = self.run_at()
        self.assertEqual(doc, risk.read(self.root))
        self.assertEqual(len(doc["prices"]["coverage"]), 10)
        later = self.run_at(NOW + timedelta(hours=1))
        self.assertEqual(self.fetch.call_count, 3)
        self.assertEqual(doc["news"]["events"], later["news"]["events"])
        notice, = later["news"]["events"]
        self.assertTrue(notice["at"].startswith("2026-12-16"))
        self.assertEqual(notice["first_seen"], NOW.isoformat())
        self.assertEqual(notice["receipt"], sha256(self.feed).hexdigest())
        self.assertEqual(gzip.decompress((self.root / (notice["receipt"] + ".gz")).read_bytes()), self.feed)
        self.assertEqual(len(list(self.root.glob("*.gz"))), 2)
        self.assertEqual(risk.phase(notice, NOW + 7 * DAY), "past")
        self.assertEqual(risk.phase(notice, NOW), "recent")
        self.assertFalse(_status(doc, NOW)[0])
        self.assertTrue(_status(doc, NOW + timedelta(minutes=90))[0])

    def test_correction_and_legitimate_empty_are_respected(self):
        first = self.run_at()
        self.feed = channel(post(SALE.replace("Singapore", "Budapest")))
        after = self.run_at(NOW + DAY)
        a, b = [v["news"]["events"][0] for v in (first, after)]
        self.assertNotEqual(a["receipt"], b["receipt"])
        self.assertEqual(b["scope"], "Budapest 2026")
        self.assertEqual(a["first_seen"], b["first_seen"])
        self.feed = channel(post("Fixed rendering issues"))
        result = self.run_at(NOW + 2 * DAY)
        self.assertEqual(result["news"]["events"], [])
        self.assertEqual(result["news"]["status"], "ok")

    def test_stale_source_never_becomes_a_fresh_empty_list(self):
        first = self.run_at()
        self.fetch.side_effect = TimeoutError("no")
        after = self.run_at(NOW + DAY)
        for k in ("news", "calendar"):
            self.assertEqual(after[k]["status"], "cached")
            self.assertEqual(after[k]["success"], first[k]["success"])
            self.assertEqual(after[k]["events"], first[k]["events"])
        self.assertEqual(after, risk.read(self.root))

    def test_bad_link_cannot_become_an_open_redirect(self):
        with self.assertRaises(ValueError):
            risk.download("https://localhost/")
        event = self.run_at()["news"]["events"][0]
        for url in ("http://blast.tv/", "https://blast.tv.evil.invalid", "https://me@blast.tv/"):
            with self.assertRaises(ValueError):
                risk._validate(dict(event, url=url))

    def test_calendar_phases_and_bootstrap_outage(self):
        self.fetch.side_effect = TimeoutError()
        doc = self.run_at()
        self.assertEqual(doc["calendar"]["status"], "fallback")
        self.assertEqual(doc["news"]["status"], "unavailable")
        e = doc["calendar"]["events"][0]
        start = datetime.fromisoformat(e["at"]).replace(tzinfo=timezone.utc)
        for days, stage in ((-8,"planned"),(-7,"week"),(-2,"week"),(-1,"tomorrow"),(0,"live")):
            self.assertEqual(risk.phase(e, start + days * DAY), stage)
        end = datetime.fromisoformat(e["end"]).replace(tzinfo=timezone.utc)
        self.assertEqual(risk.phase(e, end), "live")
        self.assertEqual(risk.phase(e, end + DAY), "past")

    def test_catalog_scope_and_release_boundary(self):
        e = self.run_at()["news"]["events"][0]
        self.assertTrue(related(e, ITEM, ["sticker"]))
        self.assertFalse(related(e, ITEM, ["knife"]))
        self.assertFalse(related(e, ITEM.replace("Singapore", "Cologne"), ["sticker"]))
        self.tools._query.return_value = [{"market_hash_name": ITEM, "tags": ["sticker"], "total": 3}]
        self.assertEqual(examples(self.tools, e), (3, [ITEM]))
        sql, args = self.tools._query.call_args.args
        self.assertNotIn("Singapore", sql)
        self.assertEqual(args[1:], (["sticker"], "Singapore 2026"))
        with self.assertRaises(ValueError):
            item_tags(self.tools, range(502))
        rows = [dict(window="1d", at=d, item=ITEM) for d in ("2026-12-16", "2026-12-17", "2026-12-24")]
        associate(self.tools, [e], rows)
        self.assertEqual([r["related"] for r in rows], [[], [e["id"]], []])
        self.assertFalse(overlaps(e, dict(window="6h", at="2026-12-16T23:09:52+00:00")))
        self.assertFalse(overlaps(e, dict(window="6h", at=e["at"], source_updated_at="2026-12-16T23:09:52+00:00")))
        self.assertTrue(overlaps(e, dict(window="6h", at=e["at"], source_updated_at=e["at"])))

    def test_failed_price_read_does_not_erase_news_or_claim_success(self):
        self.tools._query.side_effect = TimeoutError()
        doc = self.run_at()
        self.assertTrue(doc["news"]["events"])
        self.assertTrue(all(r["status"] == "error" for r in doc["prices"]["coverage"]))

    def test_corrupt_and_interrupted_reports(self):
        (self.root / "latest.json").write_bytes(b"{")
        self.assertIsNone(risk.read(self.root))
        old = self.run_at()
        with patch("src.risk_monitor.os.replace", side_effect=OSError):
            with self.assertRaises(OSError):
                self.run_at(NOW + timedelta(minutes=1))
        self.assertEqual(old, risk.read(self.root))
