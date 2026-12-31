"""Synthetic RSS fixtures. No network, credentials, game inventory or raw dumps."""

from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import Mock

from src.risk_valve import URLS, collect


NOW = datetime(2026, 12, 31, tzinfo=timezone.utc)
STORE = "https://store.steampowered.com/news/app/730/"
COMMUNITY = "https://steamcommunity.com/games/CSGO"
SALE = "<p>Singapore 2026 Major</p><li>All <b>stickers</b> in the Major Shop are now on sale.</li>"


def post(body, title="Counter-Strike 2 Update", second=53, link=STORE + "view/10"):
    return (f"<item><title>{title}</title><description><![CDATA[{body}]]></description>"
            f"<pubDate>Wed, 16 Dec 2026 23:09:{second} +0000</pubDate><link>{link}</link></item>")


def channel(*items, base=STORE):
    return f"<rss><channel><link>{base}</link>{''.join(items)}</channel></rss>".encode()


def notices(body):
    return collect(lambda url: channel(post(body)), NOW)


class ValveRiskTests(TestCase):
    def test_primary_sale_and_duplicate_editorial(self):
        feed = channel(post("Major stickers are 75% off.", title="Champion announcement", second=34),
                       post(SALE + "<p>Champions stickers are now available!</p>"), post(SALE))
        fetch = Mock(return_value=feed)
        event, = collect(fetch, NOW)
        fetch.assert_called_once_with(URLS[0])
        self.assertEqual(event["at"], "2026-12-16T23:09:53+00:00")
        self.assertEqual(event["level"], "high")
        self.assertEqual(event["tags"], ["sticker"])
        self.assertEqual(event["scope"], "Singapore 2026")
        self.assertEqual(event["title_zh"], "印花促销")
        self.assertEqual(event["title_en"], "Sticker sale")
        self.assertEqual(event["source"], "Valve")

    def test_backup_preserves_cross_feed_identity_and_real_permalink(self):
        link = COMMUNITY + "/announcements/detail/11"
        backup = channel(post(SALE, link=link), base=COMMUNITY)
        for failure in [TimeoutError(), b"<html>Maintenance</html>", b"<rss>", channel()]:
            fetch = Mock(side_effect=[failure, backup])
            event, = collect(fetch, NOW)
            self.assertEqual(event["id"], notices(SALE)[0]["id"])
            self.assertEqual(event["url"], link)
            self.assertEqual([call.args[0] for call in fetch.call_args_list], list(URLS))

    def test_malformed_feed_or_lookalike_urls_fail_closed(self):
        body = channel(post(SALE))
        for bad in [b"<!DOCTYPE rss>" + body, b"\xff", body.replace(b"730", b"731"),
                    body.replace(b"+0000", b""), body.replace(b"Wed, 16", b"n/a"),
                    channel(post(SALE, link=STORE + "view/2?next=example")),
                    channel(post(SALE, link="https://store.steampowered.com.example/news/app/730/view/1"))]:
            with self.subTest(bad=bad[:60]), self.assertRaises(ValueError):
                collect(lambda url: bad, NOW)

    def test_future_release_and_unrelated_patch_need_no_backup(self):
        body = """<p>Fixed a case where gloves were invisible.</p>
            <p>Adjusted sticker visibility. Updated knife inspect animation.</p>
            <p>Added error message for Weekly Care Package rewards.</p>
            <p>Last week we announced new weapon collections.</p>
            <p>No changes to the drop pool. Added a map to matchmaking.</p>
            <script>New skins now available.</script><img alt="Stickers on sale">"""
        fetch = Mock(return_value=channel(post(body), post(SALE).replace("2026", "2027")))
        self.assertEqual(collect(fetch, NOW), [])
        fetch.assert_called_once()
        with self.assertRaises(ValueError):
            collect(fetch, NOW.replace(tzinfo=None))

    def test_trade_up_eligibility_and_multiple_subjects(self):
        event, = notices("<p>Extended the Trade Up Contract to exchange Covert items.</p>"
                         "<li>Regular Covert inputs yield a knife or gloves.</li>")
        self.assertEqual(event["tags"], ["covert", "glove", "knife"])
        self.assertEqual(event["kind"], "trade_up")
        self.assertEqual(event["level"], "high")
        combined = notices(SALE + "<p>Souvenir items can now be selected in Trade Up Contracts.</p>")
        events = {event["kind"]: event for event in combined}
        self.assertEqual(events["trade_up"]["tags"], ["souvenir"])
        self.assertNotIn("scope", events["trade_up"])
        self.assertEqual(events["sale"]["scope"], "Singapore 2026")
        self.assertNotEqual(events["sale"]["id"], events["trade_up"]["id"])

    def test_drops_releases_and_sticker_use(self):
        fixtures = [
            ("Removed a weapon collection from the Weekly Care Package.", "drops", ["skin"]),
            ("Added the Sea Case to the drop pool.", "drops", ["case"]),
            ("A Terminal is now available as a weekly drop.", "drops", ["terminal"]),
            ("Added the Copper Case.", "supply", ["case"]),
            ("The Blue Collection is now available with 17 finishes and new gloves.",
             "supply", ["glove", "skin"]),
            ("The Team Sticker Capsule is now available.", "supply", ["capsule", "sticker"]),
            ("Added support for applying stickers to new items.", "sticker_use", ["sticker"]),
        ]
        for text, kind, tags in fixtures:
            with self.subTest(text=text):
                event, = notices(text)
                self.assertEqual(event["kind"], kind)
                self.assertEqual(event["tags"], tags)

    def test_nearby_different_edition_announcements_remain_distinct(self):
        first = post(SALE)
        second = post(SALE.replace("Singapore", "Cologne"), title="Cologne", second=15,
                      link=STORE + "view/20")
        result = collect(lambda url: channel(first, second), NOW)
        self.assertEqual([row["scope"] for row in result], ["Singapore 2026", "Cologne 2026"])
