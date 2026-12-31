"""Bounded comparisons for exact favorites, independent of public screen rankings."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from itertools import islice
from math import isfinite

from dashboard.sql_tools import ReadOnlyTools
from src.openskin_bulk import MARKETS


MAX_FAVORITES = 100
WINDOWS = ("6h", "24h")

# One publication and query clock for both windows. The live-slot index binds
# each historical receipt to the same source. Probe the history primary key
# only for selected variants. A missing prior quote leaves the fresh ask intact.
_PAIRS = """WITH quotes AS MATERIALIZED (
    SELECT q.market_hash_name, q.market_code, q.item_id, q.market_id, q.source_url,
           q.batch_id, q.observed_at, q.source_updated_at, q.eligible_until,
           q.source_freshness_seconds, q.usable_ask
    FROM marts.market_prices q
    WHERE q.market_hash_name = ANY(%s::text[]) AND q.market_code = ANY(%s::text[])
      AND q.present_in_latest_batch AND q.trusted_receipt AND q.currency='USD'
      AND q.freshness_status='fresh' AND q.checked_at<=q.eligible_until
      AND q.usable_ask>0 AND q.usable_ask<'Infinity'::numeric
    LIMIT 500
)
SELECT q.market_hash_name, q.market_code, w.hours_back, q.usable_ask,
       q.batch_id, q.observed_at, q.source_updated_at, q.eligible_until,
       b.batch_id AS previous_batch_id, b.observed_at AS previous_at,
       prior.ask AS previous_ask, prior.source_updated_at AS previous_source_updated_at
FROM quotes q CROSS JOIN (VALUES (6), (24)) w(hours_back)
LEFT JOIN ops.ingestion_batch b
  ON b.source_url=q.source_url AND b.source_mode='live' AND b.bronze_schema_version=2
 AND b.status='published' AND b.collection_hour=to_char(
     (q.observed_at AT TIME ZONE 'UTC') - make_interval(hours=>w.hours_back),
     'YYYYMMDD"T"HH24"0000Z"')
 AND q.observed_at-b.observed_at BETWEEN make_interval(hours => w.hours_back, mins => -15)
                                    AND make_interval(hours => w.hours_back, mins => 15)
LEFT JOIN LATERAL (
    SELECT h.ask, h.source_updated_at
    FROM core.fact_price_history h
    WHERE (h.batch_key,h.item_id,h.market_id)=(b.batch_key,q.item_id,q.market_id)
      AND h.observation_provenance='receipt' AND h.market_state='present'
      AND h.currency='USD' AND h.ask_state='positive'
      AND h.ask>0 AND h.ask<'Infinity'::numeric
      AND h.source_updated_at BETWEEN b.observed_at-make_interval(secs=>q.source_freshness_seconds)
                                  AND b.observed_at+interval '5 minutes'
      AND h.source_updated_at<q.source_updated_at
    LIMIT 1
) prior ON true LIMIT 1000"""


def _utc(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Expected timezone-aware timestamp")
    return value.astimezone(timezone.utc)


def _positive(price):
    return isinstance(price, Decimal) and price.is_finite() and price > 0


def _result(key, status="unavailable"):
    item, market, window = key
    return dict(item=item, market=market, window=window, status=status,
                at=None, previous_at=None, current=None, previous=None, change_pct=None,
                batch_id=None, previous_batch_id=None, source_updated_at=None,
                previous_source_updated_at=None, eligible_until=None)


def _comparison(key, row, now):
    out = _result(key)
    at, source, expiry = map(_utc, (row["observed_at"], row["source_updated_at"], row["eligible_until"]))
    current, previous = row["usable_ask"], row["previous_ask"]
    if (not _positive(current) or not row["batch_id"] or expiry < now
            or not now - timedelta(hours=2) <= at <= now + timedelta(minutes=5)
            or source > min(at, now) + timedelta(minutes=5)):
        return out
    out.update(at=at.isoformat(), source_updated_at=source.isoformat(), eligible_until=expiry.isoformat(),
               batch_id=row["batch_id"], current=format(current, "f"))
    if not _positive(previous) or not row["previous_batch_id"]:
        return out
    before, previous_source = _utc(row["previous_at"]), _utc(row["previous_source_updated_at"])
    if (abs(at - before - timedelta(hours=row["hours_back"])) > timedelta(minutes=15)
            or previous_source >= source or previous_source > before + timedelta(minutes=5)):
        return out
    pct = float((current - previous) * 100 / previous)
    if not isfinite(pct):
        return out
    out.update(status="ok", previous_at=before.isoformat(), previous=format(previous, "f"),
               previous_source_updated_at=previous_source.isoformat(),
               previous_batch_id=row["previous_batch_id"], change_pct=pct)
    return out


def scan_favorites(tools, names, now):
    """Return one row per variant, market and rolling window, even on failure."""
    now = _utc(now)
    if isinstance(names, (str, bytes)):
        raise ValueError("Expected an iterable of exact names")
    items = list(islice(names, MAX_FAVORITES + 1))
    if len(items) > MAX_FAVORITES:
        raise ValueError("Too many favorites")
    for name in items:
        ReadOnlyTools._name(name)
        if not name.strip() or "\x00" in name:
            raise ValueError("Invalid favorite")
    items = list(dict.fromkeys(items))
    if not items:
        return []
    results = {(name, market, window): None
               for name in items for market in MARKETS for window in WINDOWS}
    try:
        rows = tools._query(_PAIRS, (items, list(MARKETS)))
        for row in rows:
            key = (row["market_hash_name"], row["market_code"], f"{row['hours_back']}h")
            if key not in results or results[key] is not None:
                raise ValueError("Unexpected comparison identity")
            results[key] = _comparison(key, row, now)
    except Exception:
        # Never convert a failed or ambiguous snapshot into an all-clear.
        return [_result(key, "error") for key in results]
    return [value or _result(key) for key, value in results.items()]
