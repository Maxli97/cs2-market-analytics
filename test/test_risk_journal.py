"""V4.1 integration checks using real private stores and synthetic quote receipts."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from dashboard.favorites import remove_rule, save_rule
from src import risk_journal as journal
from src.openskin_bulk import MARKETS
from src.risk_monitor import phase


NOW = datetime(2027, 1, 4, 23, 14, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
TODAY = NOW.date()
ITEM = "StatTrak™ AK-47 | Redline (Field-Tested)"
OTHER = "AK-47 | Redline (Field-Tested)"


def quote(price="115", market="buff", *, item=ITEM, window="6h", at=NOW, before="100"):
    stamp = (at.date() - DAY).isoformat() if window == "1d" else at.isoformat()
    pct = float(100 * (Decimal(price) - Decimal(before)) / Decimal(before))
    return dict(item=item, market=market, window=window, at=stamp, status="ok",
                current=price, previous=before, change_pct=pct, batch_id="batch-" + stamp)


def comparisons(*quotes):
    """Build the same five-venue/two-window shape as the restricted price reader."""
    present = {(q["item"], q["market"], q["window"]): q for q in quotes}
    return [present.get((name, market, window),
                        dict(item=name, market=market, window=window, status="unavailable"))
            for name in sorted({q["item"] for q in quotes})
            for market in MARKETS for window in ("6h", "24h")]


class RiskJournalTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.scan = self.enterContext(patch("src.risk_journal.scan_favorites", return_value=[]))

    def publish(self, now=NOW, *, alerts=(), coverage=10, news=(), fixtures=(), status="ok"):
        doc = dict(prices=dict(alerts=alerts, coverage=[
            {"status": "ok" if i < coverage else "unavailable"} for i in range(10)]),
                   news=dict(status=status, events=news),
                   calendar=dict(status=status, events=fixtures))
        return journal.publish(self.root, None, doc, now, phase)

    def triggers(self):
        return journal.latest(self.root)[1][ITEM]["triggers"]

    def test_market_and_personal_are_independent_and_keep_exact_variant_and_direction(self):
        save_rule(self.root, ITEM, window="6h")
        moves = [quote(), quote("125", "steam"), quote("80", "csfloat")]
        self.scan.return_value = comparisons(*moves, quote("170", window="24h"))
        self.assertEqual(self.publish(alerts=moves + [quote(item=OTHER)]), "ok")
        self.assertEqual(self.triggers(), {"up": "fired", "down": "fired"})
        total, entries = journal.history(self.root, TODAY, "watch", ITEM)
        self.assertEqual(total, 2)
        grouped = {e["direction"]: e for e in entries}
        self.assertEqual(grouped["up"]["rows"], [moves[1], moves[0]])
        self.assertEqual(grouped["down"]["rows"], [moves[2]])
        self.assertEqual(journal.history(self.root, TODAY, item=OTHER)[0], 1)
        summary = journal.digest(self.root, TODAY)
        self.assertEqual(summary["groups"]["market"],
                         dict(kind="market", n=3, variants=2, multi=1, up=2, down=1))
        self.assertEqual(summary["groups"]["watch"]["n"], 2)
        self.assertEqual(summary["leaders"][0]["markets"], 2)
        self.assertEqual(summary["leaders"][0]["peak"], 25)

    def test_persisted_cooldown_crosses_midnight_and_replays_do_not_extend_it(self):
        save_rule(self.root, ITEM, cooldown=3, window="6h")
        for hours, state in ((0, "fired"), (1, "cooldown"), (2, "cooldown"), (3, "fired")):
            now = NOW + hours * HOUR
            self.scan.return_value = comparisons(quote(at=now))
            self.publish(now)
            self.assertEqual(self.triggers(), {"up": state})
            self.publish(now)
            self.assertEqual(self.triggers(), {"up": "repeat"})
        # An old receipt stays suppressed even after the cooldown has expired.
        self.publish(NOW + 8 * HOUR)
        self.assertEqual(self.triggers(), {"up": "repeat"})
        self.assertEqual(journal.history(self.root, TODAY)[0], 1)
        self.assertEqual(journal.history(self.root, TODAY + DAY)[0], 1)
        self.assertEqual(journal.digest(self.root, TODAY + DAY)["scans"], 4)

    def test_reversal_can_fire_during_prior_direction_cooldown(self):
        save_rule(self.root, ITEM, cooldown=24, window="6h")
        self.scan.return_value = comparisons(quote())
        self.publish()
        self.scan.return_value = comparisons(quote("89", at=NOW + HOUR))
        self.publish(NOW + HOUR)
        self.assertEqual(self.triggers(), {"down": "fired"})
        self.scan.return_value = comparisons(quote(at=NOW + 2 * HOUR))
        self.publish(NOW + 2 * HOUR)
        self.assertEqual(self.triggers(), {"up": "cooldown"})

    def test_exact_threshold_ignores_rounded_display_and_unselected_windows(self):
        save_rule(self.root, ITEM, threshold=5, direction="up")
        below = quote("1.049999999999999999", before="1", window="24h")
        self.assertEqual(below["change_pct"], 5.0)
        self.scan.return_value = comparisons(
            below, quote("0.94", "steam", before="1", window="24h"), quote("125"))
        self.publish()
        self.assertEqual(self.triggers(), {})
        at_threshold = quote("0.0105", before="0.01", window="24h", at=NOW + HOUR)
        self.scan.return_value = comparisons(at_threshold)
        self.publish(NOW + HOUR)
        self.assertEqual(self.triggers(), {"up": "fired"})
        self.assertEqual(journal.history(self.root, TODAY + DAY, "watch")[1][0]["rows"], [at_threshold])

    def test_history_survives_rule_disable_remove_and_recreate(self):
        rule = save_rule(self.root, ITEM, window="6h", cooldown=168)
        self.scan.return_value = comparisons(quote())
        self.publish()
        disabled = save_rule(self.root, ITEM, window="6h", enabled=False, expected=rule["revision"])
        self.scan.return_value = comparisons(quote(at=NOW + HOUR))
        self.publish(NOW + HOUR)
        self.assertEqual(self.triggers(), {})
        remove_rule(self.root, ITEM, disabled["revision"])
        self.scan.return_value = []
        self.publish(NOW + 2 * HOUR)
        self.assertEqual(journal.latest(self.root)[1], {})
        new = save_rule(self.root, ITEM, window="6h")
        self.scan.return_value = comparisons(quote(at=NOW + 3 * HOUR))
        self.publish(NOW + 3 * HOUR)
        self.assertEqual(self.triggers(), {"up": "fired"})
        self.publish(NOW + 45 * DAY)
        self.assertEqual(journal.history(self.root, TODAY)[1][0]["rule"], rule)
        self.assertEqual(journal.history(self.root, TODAY + DAY)[1][0]["rule"], new)

    def test_same_daily_close_not_refired_and_new_hourly_receipts_obey_market_gate(self):
        daily = quote(window="1d")
        self.publish(alerts=[daily, quote()])
        self.publish(NOW + HOUR, alerts=[daily, quote(at=NOW + HOUR)])
        self.publish(NOW + 6 * HOUR, alerts=[daily, quote(at=NOW + 6 * HOUR)])
        self.assertEqual(journal.history(self.root, TODAY)[0], 2)
        count, entries = journal.history(self.root, TODAY + DAY)
        self.assertEqual(count, 1)
        self.assertEqual(entries[0]["window"], "6h")
        self.assertEqual(entries[0]["rows"][0]["at"], (NOW + 6 * HOUR).isoformat())

    def test_event_stages_only_fire_once_on_successful_live_feeds(self):
        game = dict(kind="tournament", id="major", at="2027-01-11", end="2027-01-12")
        notice = dict(kind="sale", id="valve", at=NOW.isoformat())
        old = dict(notice, id="archive", at=(NOW - 8 * DAY).isoformat())
        for status in ("cached", "fallback", "unavailable"):
            self.publish(fixtures=[game], news=[notice], status=status)
        self.assertEqual(journal.history(self.root, TODAY)[0], 0)
        for days, stage in ((0, "week"), (1, None), (6, "tomorrow"), (7, "live"), (8, None)):
            now = NOW + days * DAY
            self.publish(now, fixtures=[game], news=[notice, old])
            _, rows = journal.history(self.root, now.date(), "calendar")
            self.assertEqual([e["window"] for e in rows], [stage] if stage else [])
            self.assertEqual(journal.history(self.root, now.date(), "news")[0], int(days == 0))

    def test_utc_digest_pagination_and_bound_filters(self):
        local = (NOW + HOUR).astimezone(timezone(timedelta(hours=-7)))
        self.assertEqual(local.date(), TODAY)
        n = journal.PAGE_SIZE + 3
        self.publish(local, alerts=[quote(str(110 + i), item=f"Item {i}") for i in range(n)])
        self.assertEqual(journal.digest(self.root, TODAY)["scans"], 0)
        day = TODAY + DAY
        self.assertEqual(journal.digest(self.root, day)["scans"], 1)
        self.assertEqual(len(journal.digest(self.root, day)["leaders"]), 8)
        total, first = journal.history(self.root, day)
        self.assertEqual((total, len(first)), (n, journal.PAGE_SIZE))
        total, last = journal.history(self.root, day, page=1)
        self.assertEqual((total, len(last)), (n, 3))
        ids = [e["id"] for e in first + last]
        self.assertEqual(ids, sorted(set(ids), reverse=True))
        self.assertEqual(journal.history(self.root, day, page=2), (n, []))
        self.assertEqual(journal.history(self.root, day, item="' OR 1=1 --"), (0, []))
        for opts in (dict(kind="unknown"), dict(page=-1), dict(page=True), dict(page=10001)):
            with self.assertRaises(ValueError):
                journal.history(self.root, day, **opts)
        with self.assertRaises(ValueError):
            journal.digest(self.root, NOW)

    def test_empty_checks_and_missing_or_failed_comparisons_are_distinct(self):
        self.assertEqual(self.publish(coverage=0), "ok")
        report = journal.digest(self.root, TODAY)
        self.assertEqual((report["scans"], report["min_coverage"], report["groups"]), (1, 0, {}))
        save_rule(self.root, ITEM, window="6h")
        self.assertEqual(self.publish(NOW + HOUR), "partial")
        self.scan.return_value = comparisons(dict(quote(), status="error"), quote("85", "steam"))
        self.assertEqual(self.publish(NOW + 2 * HOUR), "partial")
        self.assertEqual(self.triggers(), {"down": "fired"})
        self.scan.return_value = comparisons(dict(quote(), status="unavailable"))
        self.assertEqual(self.publish(NOW + 3 * HOUR), "ok")
        self.assertEqual(self.triggers(), {})
        report = journal.digest(self.root, TODAY + DAY)
        self.assertEqual((report["scans"], report["personal"], report["groups"]["watch"]["n"]), (3, 0, 1))

    def test_out_of_order_and_failed_transactions_preserve_previous_state(self):
        self.publish(alerts=[quote()])
        before = journal.latest(self.root), journal.digest(self.root, TODAY)
        with self.assertRaises(ValueError):
            self.publish(NOW - HOUR, alerts=[quote("80")])
        with self.assertRaises(ValueError):
            self.publish(NOW.replace(tzinfo=None))
        bad = dict(quote("80", item=OTHER), change_pct=float("inf"))
        with self.assertRaises(ValueError):
            self.publish(NOW + HOUR, alerts=[quote("80"), bad])
        self.assertEqual((journal.latest(self.root), journal.digest(self.root, TODAY)), before)
        self.assertEqual(journal.history(self.root, TODAY + DAY)[0], 0)
        self.publish(NOW + HOUR, alerts=[quote("80")])
        self.assertEqual(journal.history(self.root, TODAY + DAY)[0], 1)
