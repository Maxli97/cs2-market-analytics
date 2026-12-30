"""On-demand V3 screens. Every query is bounded to one known market."""
from datetime import datetime, timezone

from dashboard.market_analysis import anomalies, panel
from src.openskin_bulk import MARKETS


_SPREADS = """WITH paired AS MATERIALIZED (
    SELECT market_hash_name,market_code,usable_ask AS ask,bid,
           checked_at,eligible_until,observed_at,source_updated_at,batch_id
    FROM marts.market_prices
    WHERE batch_id = (
        SELECT batch_id FROM ops.ingestion_batch
        WHERE status='published' AND source_mode='live' AND bronze_schema_version=2 AND observed_at IS NOT NULL
        ORDER BY observed_at DESC,batch_id DESC LIMIT 1
    ) AND market_code=%s AND currency='USD' AND freshness_status='fresh'
      AND present_in_latest_batch AND trusted_receipt AND checked_at<=eligible_until
      AND usable_ask=ask AND ask_state='positive' AND bid_state='positive'
      AND bid>0 AND bid<=usable_ask AND usable_ask<'Infinity'::numeric
)
SELECT *, ask-bid AS spread,200*(ask-bid)/(ask+bid) AS relative_pct FROM paired
ORDER BY relative_pct,market_hash_name LIMIT 20"""

_ACTIVITY = """SELECT p.market_hash_name,p.market_code,p.revision,p.last_day,
       v.volume,v.active_days,v.reported_days
FROM marts.provider_daily p
CROSS JOIN LATERAL (
    SELECT sum((d.sample->>1)::bigint) AS volume,
           count(*) FILTER(WHERE (d.sample->>1)::bigint>0) AS active_days,
           count(*) AS reported_days
    FROM jsonb_each(p.samples) d(day,sample)
    WHERE d.day BETWEEN to_char(p.last_day-6,'YYYY-MM-DD') AND to_char(p.last_day,'YYYY-MM-DD')
      AND d.sample->>1 IS NOT NULL
) v
WHERE p.market_code=%s AND p.last_day < (statement_timestamp() AT TIME ZONE 'UTC')::date
  AND v.reported_days=7 AND v.volume>0
ORDER BY v.volume DESC,p.market_hash_name LIMIT 20"""

_LAST_VOLUME = """WITH reported AS (
    SELECT market_hash_name,market_code,revision,last_day,1 AS active_days,1 AS reported_days,
           (samples->to_char(last_day,'YYYY-MM-DD')->>1)::bigint AS volume
    FROM marts.provider_daily
    WHERE market_code=%s AND last_day < (statement_timestamp() AT TIME ZONE 'UTC')::date
)
SELECT * FROM reported WHERE volume>0 ORDER BY volume DESC,market_hash_name LIMIT 20"""

# Only the largest one-day moves are candidates. The robust test runs after
# limiting the candidate set. The screen makes no claim about untested items.
_MOVES = """WITH candidates AS MATERIALIZED (
    SELECT market_hash_name,market_code,first_day,last_day,revision,request_id,
           wire_sha256,daily_sha256,received_at,samples,
           abs(b.close-a.close)/a.close AS magnitude
    FROM marts.candle_daily
    CROSS JOIN LATERAL jsonb_to_record(samples -> to_char(last_day-1,'YYYY-MM-DD'))
        AS a(close numeric,valid integer)
    CROSS JOIN LATERAL jsonb_to_record(samples -> to_char(last_day,'YYYY-MM-DD'))
        AS b(close numeric,valid integer)
    WHERE market_code=%s AND last_day < (statement_timestamp() AT TIME ZONE 'UTC')::date
      AND a.valid BETWEEN 1 AND 24 AND b.valid BETWEEN 1 AND 24
      AND a.close>0 AND b.close>0 AND a.close<'Infinity'::numeric AND b.close<'Infinity'::numeric
    ORDER BY magnitude DESC,market_hash_name LIMIT 50
)
SELECT c.*,v.samples AS native_samples,v.request_id AS native_request,
       v.wire_sha256 AS native_hash,v.received_at AS native_receipt
FROM candidates c LEFT JOIN LATERAL (
    SELECT samples,request_id,wire_sha256,received_at FROM marts.provider_daily p
    WHERE c.market_code='steam' AND p.market_hash_name=c.market_hash_name AND p.market_code=c.market_code
      AND p.revision=c.revision AND p.first_day=c.first_day AND p.last_day=c.last_day
    LIMIT 1
) v ON true
ORDER BY c.magnitude DESC,c.market_hash_name LIMIT 50"""


def screen(tools, kind, market):
    if market not in MARKETS or kind not in ("spreads", "volume", "volume7", "moves"):
        raise ValueError("Unknown market or screen")
    if kind == "spreads":
        if market == "skinport":
            raise ValueError("Skinport bids are not supplied")
        return tools._query(_SPREADS, (market,))
    if kind in ("volume", "volume7"):
        if market != "steam":
            raise ValueError("Only Steam volume is verified")
        return tools._query(_ACTIVITY if kind == "volume7" else _LAST_VOLUME, (market,))

    today = datetime.now(timezone.utc).date()
    results = []
    for row in tools._query(_MOVES, (market,)):
        # Only use the native daily count for context. Its price is not a close.
        native = []
        if row["native_samples"] is not None:
            native = [dict(row, samples=row["native_samples"], request_id=row["native_request"],
                           wire_sha256=row["native_hash"], received_at=row["native_receipt"], daily_sha256=None)]
        points = panel(row["market_hash_name"], [row], native, today)[market]
        end = anomalies(points)[-1]
        if end["flag"]:
            results.append({key: end[key] for key in (
                "market_hash_name", "market_code", "price_date", "close", "valid", "change_pct",
                "center_pct", "threshold_pp", "reference_count", "volume", "volume_ratio",
                "revision", "request_id", "daily_sha256")})
    return results
