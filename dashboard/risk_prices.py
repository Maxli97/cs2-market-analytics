"""V4 snapshot of observed USD asks and independent UTC closing-price shocks."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from math import isfinite

from dashboard.market_analysis import anomalies, panel
from src.openskin_bulk import MARKETS


_FLOOR = Decimal("0.10")  # Minimum endpoint and minimum absolute move in USD.
_ASK_PCT = Decimal("10")
_DAY = timedelta(days=1)

# Select one indexed prior live slot for the *same* source, even on morning
# catch-up. Never use the sixth previous row or fill an absent hour. The view
# gates today's quote. Evaluate the old source age at its own receipt.
_ASKS = """WITH latest AS MATERIALIZED (
    SELECT batch_id,source_url,observed_at
    FROM ops.ingestion_batch
    WHERE status='published' AND source_mode='live' AND bronze_schema_version=2
      AND observed_at IS NOT NULL
    ORDER BY observed_at DESC,batch_id DESC LIMIT 1
), earlier AS MATERIALIZED (
    SELECT b.batch_key,b.batch_id,b.observed_at
    FROM ops.ingestion_batch b JOIN latest n USING(source_url)
    WHERE b.status='published' AND b.source_mode='live' AND b.bronze_schema_version=2
      AND b.collection_hour=to_char((n.observed_at AT TIME ZONE 'UTC') - interval '6 hours',
                                   'YYYYMMDD"T"HH24"0000Z"')
      AND n.observed_at-b.observed_at BETWEEN interval '345 minutes' AND interval '375 minutes'
    LIMIT 1
), pairs AS MATERIALIZED (
    SELECT q.market_hash_name,q.market_code,q.observed_at,q.source_updated_at,
           q.batch_id,q.eligible_until,q.usable_ask AS new_price,
           h.ask AS old_price,h.source_updated_at AS prior_source
    FROM marts.market_prices q
    JOIN core.fact_price_history h ON (h.item_id,h.market_id)=(q.item_id,q.market_id)
    WHERE q.market_code=%s AND q.batch_id=(SELECT batch_id FROM latest)
      AND h.batch_key=(SELECT batch_key FROM earlier)
      AND q.freshness_status='fresh' AND q.checked_at<=q.eligible_until
      AND q.present_in_latest_batch AND q.trusted_receipt AND q.currency='USD'
      AND q.usable_ask>=%s AND q.usable_ask<'Infinity'::numeric
      AND h.observation_provenance='receipt' AND h.market_state='present'
      AND h.currency='USD' AND h.ask_state='positive' AND h.ask>=%s AND h.ask<'Infinity'::numeric
      AND h.source_updated_at BETWEEN
          (SELECT observed_at FROM earlier)-make_interval(secs=>q.source_freshness_seconds)
          AND (SELECT observed_at FROM earlier)+interval '5 minutes'
      AND q.source_updated_at>h.source_updated_at
)
SELECT counts.*,hits.* FROM (
    SELECT count(*) AS checked,(SELECT observed_at FROM latest) AS as_of,
           (SELECT observed_at FROM earlier) AS prior_at,(SELECT batch_id FROM earlier) AS prior_batch
    FROM pairs
) counts LEFT JOIN (
    SELECT * FROM pairs WHERE abs(new_price-old_price)>=%s
      AND abs(new_price-old_price)*100 >= old_price*%s
    ORDER BY abs(new_price-old_price)/old_price DESC,market_hash_name LIMIT 50
) hits ON true LIMIT 50"""

# Project the rolling receipt map only for the bounded shortlist. Looking up
# the dated sources for every variant before ranking can exceed the reader's
# statement timeout. Both stages see the same published revision. Check the
# exact target after materialization. Pushing equality through the rolling
# view produced repeated scans of the same market on the pilot.
_CLOSES = """WITH candidates AS MATERIALIZED (
    SELECT market_hash_name,market_code,first_day,last_day,revision,
           request_id,wire_sha256,daily_sha256,received_at,samples,
           abs(b.close-a.close)/a.close AS magnitude
    FROM marts.candle_daily
    CROSS JOIN LATERAL jsonb_to_record(samples -> to_char(last_day-1,'YYYY-MM-DD'))
        AS a(close numeric,valid integer)
    CROSS JOIN LATERAL jsonb_to_record(samples -> to_char(last_day,'YYYY-MM-DD'))
        AS b(close numeric,valid integer)
    WHERE market_code=%s AND last_day < (statement_timestamp() AT TIME ZONE 'UTC')::date
      AND a.valid BETWEEN 2 AND 24 AND b.valid BETWEEN 2 AND 24
      AND a.close>=%s AND a.close<'Infinity'::numeric
      AND b.close>=%s AND b.close<'Infinity'::numeric AND abs(b.close-a.close)>=%s
    ORDER BY magnitude DESC,market_hash_name LIMIT 50
)
SELECT c.*,s.lineage FROM candidates c CROSS JOIN LATERAL (
    SELECT lineage FROM marts.candle_daily d
    WHERE d.market_hash_name=c.market_hash_name AND d.market_code=c.market_code
      AND d.revision=c.revision LIMIT 1
) s WHERE c.last_day=%s AND c.last_day=(statement_timestamp() AT TIME ZONE 'UTC')::date-1
ORDER BY c.magnitude DESC,c.market_hash_name LIMIT 50"""


def _utc(stamp):
    if not isinstance(stamp, datetime) or stamp.utcoffset() is None:
        raise ValueError("Expected timezone-aware receipt")
    return stamp.astimezone(timezone.utc)


def _alert(row, market, window, start, end, previous, current, **evidence):
    item = row["market_hash_name"]
    if (row["market_code"] != market or not isinstance(item, str) or not item.strip()
            or any(type(p) is not Decimal or not p.is_finite() or p < _FLOOR
                   for p in (previous, current)) or abs(current - previous) < _FLOOR):
        raise ValueError("Unusable price pair")
    pct = 100 * (current - previous) / previous
    if not isfinite(float(pct)) or (window == "6h" and abs(pct) < _ASK_PCT):
        raise ValueError("Invalid price change")
    return dict(item=item, market=market, window=window, previous_at=start.isoformat(),
                at=end.isoformat(), previous=format(previous, "f"), current=format(current, "f"),
                change_pct=float(pct), **evidence)


def _asks(tools, market, now):
    rows = tools._query(_ASKS, (market, _FLOOR, _FLOOR, _FLOOR, _ASK_PCT))
    if not rows or not rows[0]["checked"]:
        return [], 0, None
    info = rows[0]
    start, end = _utc(info["prior_at"]), _utc(info["as_of"])
    if (abs(end - start - timedelta(hours=6)) > timedelta(minutes=15)
            or not now - timedelta(hours=2) <= end <= now + timedelta(minutes=5)):
        return [], 0, None
    alerts = []
    for row in rows:
        if row["market_hash_name"] is None:  # Counted eligible pairs, no shocks.
            continue
        if (_utc(row["observed_at"]) != end or _utc(row["eligible_until"]) < now
                or _utc(row["source_updated_at"]) <= _utc(row["prior_source"])):
            raise ValueError("Inconsistent ask receipts")
        alerts.append(_alert(
            row, market, "6h", start, end, row["old_price"], row["new_price"],
            batch_id=row["batch_id"], previous_batch_id=info["prior_batch"],
            source_updated_at=_utc(row["source_updated_at"]).isoformat(),
            previous_source_updated_at=_utc(row["prior_source"]).isoformat(),
            eligible_until=_utc(row["eligible_until"]).isoformat(),
        ))
    return alerts, info["checked"], end.isoformat()


def _receipt(point):
    stamp = point["received_at"]
    if isinstance(stamp, str):
        stamp = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    return dict(request_id=point["request_id"], wire_sha256=point["wire_sha256"],
                daily_sha256=point["daily_sha256"], received_at=_utc(stamp).isoformat())


def _closes(tools, market, now):
    target = now.date() - _DAY
    rows = tools._query(_CLOSES, (market, _FLOOR, _FLOOR, _FLOOR, target))
    alerts, tested = [], 0
    for row in rows:
        if row["last_day"] != target:
            raise ValueError("Daily publication missed the target date")
        points = panel(row["market_hash_name"], [row], [], now.date())[market]
        if len(points) < 2 or min(points[-1]["valid"], points[-2]["valid"]) < 2:
            continue
        previous, current = points[-2], anomalies(points)[-1]
        if current["flag"] is None:
            continue
        tested += 1
        if current["flag"]:
            alerts.append(_alert(
                row, market, "1d", target - _DAY, target, previous["close"], current["close"],
                revision=row["revision"], receipt=_receipt(current), previous_receipt=_receipt(previous),
                valid=current["valid"], previous_valid=previous["valid"],
                reference_count=current["reference_count"], center_pct=float(current["center_pct"]),
                threshold_pp=float(current["threshold_pp"]),
            ))
    return alerts, tested, target.isoformat() if rows else None


def scan(tools, now):
    """Run ten bounded read-only screens. Isolate timeouts and missing data.

    A six-hour check counts fresh, comparable pairs. Daily checks count
    candidates with a valid prior-only robust reference. Flags are capped
    at 50 per market/window, not estimates of market-wide prevalence.
    """
    now = _utc(now)
    alerts, coverage = [], []
    for window, screen in (("6h", _asks), ("1d", _closes)):
        for market in MARKETS:
            try:
                moves, checked, at = screen(tools, market, now)
                status = "ok" if checked else "unavailable"
            except Exception:
                # A broken source must not expose a database exception in
                # public snapshots or replace missing evidence with zero.
                moves, checked, at, status = [], 0, None, "error"
            alerts.extend(moves)
            coverage.append(dict(market=market, window=window, status=status,
                                 checked=checked, flagged=len(moves), at=at))
    alerts.sort(key=lambda row: (-abs(row["change_pct"]), row["item"], row["market"], row["window"]))
    return dict(alerts=alerts, coverage=coverage)
