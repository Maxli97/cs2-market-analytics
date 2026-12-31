"""Public CS2 tournament calendar. No browser, account, or third-party API key."""

from datetime import datetime, timedelta, timezone
import json
import re


URLS = ("https://blast.tv/cs/tournaments",)
_PAYLOAD = "window.__reactRouterContext.streamController.enqueue("
_CARD = re.compile(r'href="/cs/tournaments/([a-z0-9][a-z0-9-]{0,95})"')
_FIELDS = ("id", "name", "startDate", "endDate")


def _event(slug, title, start, end, source="BLAST", *, backup=False):
    url = (f"https://pro.eslgaming.com/tour/details/{slug}/" if source == "ESL"
           else f"{URLS[0]}/{slug}")
    zh = "参赛战队和选手的印花可能获得更多关注。赛程无法确定价格涨跌。"
    en = "Team and player stickers may attract attention. The schedule gives no price direction."
    if backup:
        zh = "备用赛历（2026-12-31 核对），请查阅官方最新日期。" + zh
        en = "Backup schedule checked on 2026-12-31. Confirm dates with the organizer. " + en
    return dict(id=f"tournament:{slug}", source=source, url=url, at=start, end=end,
                kind="tournament", level="watch", title_zh=title, title_en=title,
                detail_zh=zh, detail_en=en, tags=["sticker"])


def _calendar_rows(html):
    """Read the public card dates from static JSON, without evaluating JavaScript.

    BLAST renders titles and links in the HTML and supplies dates separately as
    references into a JSON table. Resolve field names afresh for every response.
    A card missing its dates must not silently disappear from the last good list.
    """
    cards = set(_CARD.findall(html))
    _, marker, payload = html.partition(_PAYLOAD)
    if not marker or not cards or len(cards) > 500:
        raise ValueError("Missing or unexpected tournament calendar")
    raw, offset = json.JSONDecoder().raw_decode(payload)
    if not isinstance(raw, str) or not payload[offset:].lstrip().startswith(")"):
        raise ValueError("Invalid calendar payload")
    table = json.loads(raw)
    if not isinstance(table, list) or len(table) > 50000:
        raise ValueError("Invalid calendar table")
    keys = ["_" + str(table.index(name)) for name in _FIELDS]

    def resolve(index):
        if type(index) is not int or not 0 <= index < len(table):
            raise ValueError("Invalid calendar reference")
        if not isinstance(table[index], str):
            raise ValueError("Invalid calendar value")
        return table[index]

    rows = {}
    for record in table:
        if not isinstance(record, dict) or not all(key in record for key in keys):
            continue
        slug = resolve(record[keys[0]])
        if slug not in cards:
            continue
        values = tuple(resolve(record[key]) for key in keys[1:])
        if rows.setdefault(slug, values) != values:
            raise ValueError("Conflicting tournament records")
    if rows.keys() != cards:
        raise ValueError("Incomplete tournament calendar")
    return rows


def _utc(value):
    if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z", value):
        raise ValueError("Missing UTC tournament time")
    return datetime.fromisoformat(value[:-1] + "+00:00")


def collect(fetch, now):
    """Keep yesterday's final for the next closed-day price comparison."""
    today = now.astimezone(timezone.utc).date()
    rows = _calendar_rows(fetch(URLS[0]).decode("utf-8"))
    events = []
    for slug, (title, start, end) in rows.items():
        first, last = _utc(start), _utc(end)
        if first > last:
            raise ValueError("Inverted tournament dates")
        if last.date() < today - timedelta(days=1):
            continue
        if not re.fullmatch(r"[\w .:&'’+()/-]{1,100}", title) or not title.strip():
            raise ValueError("Invalid tournament title")
        events.append(_event(slug, title, first.date().isoformat(), last.date().isoformat()))
    if not events:
        raise ValueError("No active or upcoming tournament dates")
    return sorted(events, key=lambda row: (row["at"], row["id"]))


def fallback(now):
    """Small explicit backup when no successful snapshot is available.

    Dates checked against each linked detail page on 2026-12-31. Use tournament
    dates, not arena ticket dates or media days. Preserve IDs on live recovery.
    """
    known = (
        ("blast-premier-event-1-2027", "BLAST Premier Bounty S1 2027", "2027-01-14", "2027-01-24", "BLAST"),
        ("iem-krakow-2027", "IEM Kraków 2027", "2027-01-27", "2027-02-07", "ESL"),
        ("iem-rio-2027", "IEM Rio 2027", "2027-05-03", "2027-05-09", "ESL"),
        ("iem-cologne-2027", "IEM Cologne 2027", "2027-08-04", "2027-08-15", "ESL"),
        ("iem-beijing-2027", "IEM Beijing 2027", "2027-11-01", "2027-11-07", "ESL"),
    )
    today = now.astimezone(timezone.utc).date().isoformat()
    return [_event(*row, backup=True) for row in known if row[3] >= today]
