"""Bounded rankings for observed asks and daily closes derived from hourly history."""

from decimal import Decimal
import re

from dashboard.sql_tools import _bound
from src.openskin_bulk import MARKETS


# Give PostgreSQL an indexed batch predicate before comparing all variants.
# The serving view remains authoritative for eligibility, including expiry.
_LIVE = """WITH latest AS MATERIALIZED (
    SELECT item_id, market_hash_name, market_code, usable_ask, batch_id,
           observed_at, checked_at, eligible_until, source_updated_at
    FROM marts.market_prices
    WHERE batch_id = (
        SELECT batch_id FROM ops.ingestion_batch
        WHERE status = 'published' AND source_mode = 'live'
          AND bronze_schema_version = 2 AND observed_at IS NOT NULL
        ORDER BY observed_at DESC, batch_id DESC LIMIT 1
    ) AND market_hash_name ILIKE %s ESCAPE '\\'
), bounds AS (
    SELECT *, min(usable_ask) OVER variant AS low_ask,
              max(usable_ask) OVER variant AS high_ask
    FROM latest WHERE usable_ask > 0
    WINDOW variant AS (PARTITION BY item_id)
)
SELECT market_hash_name, batch_id, observed_at, checked_at, low_ask, high_ask,
       high_ask - low_ask AS spread_usd,
       100 * (high_ask - low_ask) / low_ask AS spread_pct,
       count(DISTINCT market_code) AS market_count,
       array_agg(market_code ORDER BY market_code) FILTER (WHERE usable_ask = low_ask) AS low_markets,
       array_agg(market_code ORDER BY market_code) FILTER (WHERE usable_ask = high_ask) AS high_markets,
       min(eligible_until) AS eligible_until, min(source_updated_at) AS oldest_source_at,
       max(source_updated_at) AS newest_source_at
FROM bounds
WHERE low_ask >= %s
GROUP BY market_hash_name, batch_id, observed_at, checked_at, low_ask, high_ask
HAVING count(DISTINCT market_code) >= 2
ORDER BY {order}, market_hash_name LIMIT %s"""

# Read only the two exact UTC bars in the latest completed candle revision.
# Project each bar once without expanding the series or materializing its JSON.
_HISTORY = """WITH periods AS (
    SELECT market_hash_name, market_code, revision, request_id, wire_sha256, daily_sha256,
           received_at, samples, first_day, last_day - %s::integer AS start_date, last_day AS end_date
    FROM marts.candle_daily
    WHERE market_code = ANY(%s::text[]) AND market_hash_name ILIKE %s ESCAPE '\\'
), endpoints AS (
    SELECT market_hash_name, market_code, revision, request_id, wire_sha256, daily_sha256,
           received_at, start_date, end_date,
           a.close AS start_price, a.valid AS start_valid_hours, a.hours AS start_hours,
           b.close AS end_price, b.valid AS end_valid_hours, b.hours AS end_hours
    FROM periods
    CROSS JOIN LATERAL jsonb_to_record(samples -> to_char(start_date, 'YYYY-MM-DD'))
        AS a(close numeric, valid integer, hours integer)
    CROSS JOIN LATERAL jsonb_to_record(samples -> to_char(end_date, 'YYYY-MM-DD'))
        AS b(close numeric, valid integer, hours integer)
    WHERE start_date >= first_day AND end_date < (statement_timestamp() AT TIME ZONE 'UTC')::date
), ranked AS MATERIALIZED (
    SELECT *, end_price - start_price AS change_usd,
           100 * (end_price - start_price) / start_price AS change_pct
    FROM endpoints
    WHERE start_price > 0 AND end_price > 0
      AND start_price < 'Infinity'::numeric AND end_price < 'Infinity'::numeric
      AND start_valid_hours BETWEEN 1 AND start_hours AND start_hours <= 24
      AND end_valid_hours BETWEEN 1 AND end_hours AND end_hours <= 24
      AND start_price >= %s AND end_price {direction} start_price
    ORDER BY change_pct {order}, market_hash_name, market_code LIMIT %s
)
SELECT r.*,
       CASE WHEN src.lineage IS NULL OR src.lineage = '{{}}'::jsonb THEN r.request_id
            ELSE src.lineage -> to_char(r.start_date, 'YYYY-MM-DD') ->> 0 END AS start_request_id,
       CASE WHEN src.lineage IS NULL OR src.lineage = '{{}}'::jsonb THEN r.wire_sha256
            ELSE src.lineage -> to_char(r.start_date, 'YYYY-MM-DD') ->> 1 END AS start_wire_sha256
FROM ranked r
JOIN LATERAL (
    SELECT d.lineage FROM marts.candle_daily d
    WHERE d.market_hash_name = r.market_hash_name AND d.market_code = r.market_code
      AND d.revision = r.revision
    LIMIT 1
) src ON true
ORDER BY r.change_pct {order}, r.market_hash_name, r.market_code"""

_QUERIES = {
    "cheapest": _LIVE.format(order="low_ask ASC"),
    "spread": _LIVE.format(order="spread_pct DESC"),
    "gainers": _HISTORY.format(direction=">", order="DESC"),
    "losers": _HISTORY.format(direction="<", order="ASC"),
}


def rankings(tools, kind, *, days=7, market=None, search="", min_price=0, limit=20):
    """Rank by USD minimum, relative spread, or signed daily close-to-close change.

    The price floor applies to the lowest eligible ask or the starting daily
    close. Filtering individual asks first could invent a higher minimum.
    """
    if not isinstance(kind, str) or kind not in _QUERIES:
        raise ValueError("Unknown ranking")
    if type(days) is not int or days not in (1, 7, 14):
        raise ValueError("Expected 1, 7 or 14 days")
    live = kind in ("cheapest", "spread")
    if market is not None and (live or market not in MARKETS):
        raise ValueError("A market filter requires a historical ranking and a known market")
    if not isinstance(search, str) or len(search) > 150 or "\x00" in search:
        raise ValueError("Expected a search string up to 150 characters")
    escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    text = str(min_price)
    if len(text) > 32 or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", text):
        raise ValueError("Expected a non-negative USD amount in decimal notation")
    floor = Decimal(text)
    filters = (f"%{escaped}%", floor, _bound(limit, 1, 50, "limit"))
    params = filters if live else (days, [market] if market else list(MARKETS), *filters)
    return tools._query(_QUERIES[kind], params)


def eligible_quotes(rows):
    """Keep only trustworthy, still-eligible rows from a latest_prices result."""
    comparable = []
    for row in rows[:5]:
        amount = row.get("usable_ask")
        if (row.get("freshness_status") == "fresh" and row.get("currency") == "USD"
                and row.get("present_in_latest_batch") is True and row.get("trusted_receipt") is True
                and isinstance(amount, Decimal) and amount.is_finite() and amount > 0
                and amount == row.get("ask") and row.get("ask_state") == "positive"
                and row.get("checked_at") is not None and row.get("eligible_until") is not None
                and row["checked_at"] <= row["eligible_until"]):
            comparable.append(row)
    return comparable


def compare_markets(rows):
    """Return one live ranking row, or None if the evidence cannot be compared."""
    if len(rows) > len(MARKETS):
        return None
    quotes = eligible_quotes(rows)
    codes = {row.get("market_code") for row in quotes}
    if len(codes) < 2 or len(codes) != len(quotes) or not codes.issubset(MARKETS):
        return None
    keys = ("market_hash_name", "batch_id", "observed_at", "checked_at")
    result = {key: quotes[0].get(key) for key in keys}
    if any(not value or any(row.get(key) != value for row in quotes) for key, value in result.items()):
        return None
    sources = [row.get("source_updated_at") for row in quotes]
    if None in sources:
        return None
    prices = {row["market_code"]: row["usable_ask"] for row in quotes}
    low, high = min(prices.values()), max(prices.values())
    return {
        **result, "market_count": len(prices), "low_ask": low, "high_ask": high,
        "low_markets": sorted(code for code, price in prices.items() if price == low),
        "high_markets": sorted(code for code, price in prices.items() if price == high),
        "spread_usd": high - low, "spread_pct": 100 * (high - low) / low,
        "eligible_until": min(row["eligible_until"] for row in quotes),
        "oldest_source_at": min(sources), "newest_source_at": max(sources),
    }
