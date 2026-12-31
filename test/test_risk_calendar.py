"""Synthetic public schedule fixtures. Tests never access the network."""

from datetime import datetime, timedelta, timezone
import json
from unittest import TestCase
from unittest.mock import Mock

from src.risk_calendar import URLS, collect, fallback


NOW = datetime(2027, 1, 20, tzinfo=timezone.utc)
IEM = ("iem-krakow-2027", "IEM Kraków 2027", "2027-01-27T09:00:00.000Z", "2027-02-07T13:00:00.000Z")
LIVE = ("winter-cup", "Winter Cup", "2026-12-31T14:00:00Z", "2027-01-20T10:00:00Z")


def page(*rows, extra="", ref=None):
    table = ["unrelated", "name", "endDate", "id", "startDate"]
    links = []
    for slug, title, first, last in rows:
        links.append(f'<a href="/cs/tournaments/{slug}">{title}</a>')
        n = len(table)
        table.extend([slug, title, first, last])
        table.append({"_3": n, "_1": n+1, "_4": n+2 if ref is None else ref, "_2": n+3})
    payload = json.dumps(json.dumps(table) + "\n")
    return ("".join(links) + extra + "<script>window.__reactRouterContext.streamController.enqueue("
            + payload + ");</script>").encode()


class TournamentCalendarTests(TestCase):
    def test_single_fixed_request_utc_and_deduplication(self):
        fetch = Mock(return_value=page(IEM, LIVE, IEM))
        events = collect(fetch, NOW)
        fetch.assert_called_once_with("https://blast.tv/cs/tournaments")
        self.assertEqual(URLS, (fetch.call_args.args[0],))
        self.assertEqual([r["title_en"] for r in events], ["Winter Cup", "IEM Kraków 2027"])
        event = events[1]
        self.assertEqual((event["at"], event["end"]), ("2027-01-27", "2027-02-07"))
        self.assertEqual(event["url"], URLS[0] + "/iem-krakow-2027")
        self.assertEqual((event["kind"], event["level"], event["tags"]), ("tournament", "watch", ["sticker"]))
        self.assertIn("印花", event["detail_zh"])
        self.assertIn("stickers", event["detail_en"])

    def test_utc_end_is_inclusive_and_expired_schedule_is_unavailable(self):
        next_day = NOW + timedelta(days=1)
        local = next_day.astimezone(timezone(timedelta(hours=-7)))
        self.assertEqual([e["title_zh"] for e in collect(lambda _: page(IEM, LIVE), local)], [LIVE[1], IEM[1]])
        local += timedelta(days=1)
        self.assertEqual([e["title_zh"] for e in collect(lambda _: page(IEM, LIVE), local)], [IEM[1]])
        with self.assertRaisesRegex(ValueError, "upcoming"):
            collect(lambda _: page(LIVE), local)

    def test_date_correction_updates_same_id_but_conflict_invalidates_snapshot(self):
        revised = (*IEM[:2], "2027-01-28T09:00:00Z", IEM[-1])
        before = collect(lambda _: page(IEM), NOW)[0]
        after = collect(lambda _: page(revised), NOW)[0]
        self.assertEqual(before["id"], after["id"])
        self.assertNotEqual(before["at"], after["at"])
        with self.assertRaisesRegex(ValueError, "Conflicting"):
            collect(lambda _: page(IEM, revised), NOW)

    def test_untrusted_or_partial_page_fails_closed(self):
        for wire in (b"", b"<html>Access denied</html>", page(), page(IEM)[:-20],
                     page(IEM, extra='<a href="/cs/tournaments/missing">Other</a>'),
                     page(("https://untrusted.invalid", *IEM[1:])),
                     page((IEM[0], "<script>unsafe</script>", *IEM[2:])),
                     page((*IEM[:2], IEM[3], IEM[2])),
                     page((*IEM[:2], "2027-01-27", IEM[3])),
                     page((*IEM[:2], "2027-02-30T00:00:00Z", IEM[3])),
                     *(page(IEM, ref=x) for x in (True, -1, 999, 9, "7"))):
            with self.subTest(wire=wire[:60]), self.assertRaises(ValueError):
                collect(lambda _: wire, NOW)

    def test_errors_never_silently_substitute_the_backup(self):
        with self.assertRaises(TimeoutError):
            collect(Mock(side_effect=TimeoutError()), NOW)
        backup = fallback(NOW)
        self.assertEqual(len(backup), 5)
        live = collect(lambda _: page(IEM), NOW)[0]
        self.assertEqual(backup[1]["id"], live["id"])
        self.assertEqual(backup[1]["url"], "https://pro.eslgaming.com/tour/details/iem-krakow-2027/")
        self.assertTrue(all("备用" in row["detail_zh"] and "Backup" in row["detail_en"] for row in backup))
        self.assertFalse(fallback(datetime(2028, 1, 1, tzinfo=timezone.utc)))
