"""One exact variant, separate sources and UTC calendars. No market orders."""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from statistics import correlation, median

from dashboard.candles import candle_trends
from dashboard.rankings import eligible_quotes
from dashboard.trends import daily_trends
from src.openskin_bulk import MARKETS


DAY = timedelta(days=1)
MIN_REFERENCE = 10
REFERENCE_DAYS = 14
MAD_MULTIPLIER = Decimal("1.4826")
SCORE_LIMIT = Decimal("3.5")
MIN_DEVIATION_PP = Decimal("5")


def panel(item, candles, native, today):
    """Join only native per-day counts, never native prices or rolling 24h volume."""
    for rows in (candles, native):
        if len(rows) > len(MARKETS) or any(r["market_hash_name"] != item for r in rows):
            raise ValueError("Expected a single exact item")
    bars = candle_trends(candles, 365, as_of=today)
    volumes = {}
    if candles and native:
        keys = ("first_day", "last_day", "revision")
        if any(candles[0][k] != native[0][k] for k in keys):
            raise ValueError("Daily sources do not have a common publication")
        for row in daily_trends(native, "provider", 365, as_of=today):
            # The API describes traded units only for Steam. Other markets
            # can return undocumented counts, which stay in the raw view.
            if row["market_code"] == "steam" and row["volume"] is not None:
                volumes[row["market_code"], row["price_date"]] = row
    markets = defaultdict(list)
    for bar in bars:
        market, day = bar["market_code"], bar["price_date"]
        daily = volumes.get((market, day), {})
        markets[market].append({
            **bar, "volume": daily.get("volume"),
            "volume_request_id": daily.get("request_id"),
            "volume_received_at": daily.get("received_at"),
        })
    return dict(markets)


def validate_series(points):
    """Require explicit holes. A positional lag must equal its calendar lag."""
    if not 1 <= len(points) <= 365:
        raise ValueError("Expected 1–365 UTC candles")
    first = points[0]
    keys = ("market_hash_name", "market_code", "revision")
    if (first.get("market_code") not in MARKETS or not first.get("market_hash_name")
            or type(first.get("revision")) is not int or type(first.get("price_date")) is not date):
        raise ValueError("Invalid market, variant or revision")
    for i, p in enumerate(points):
        if (p.get("source") != "candles" or any(p.get(k) != first[k] for k in keys)
                or p.get("price_date") != first["price_date"] + i * DAY):
            raise ValueError("Mixed or misaligned series")
        close, valid = p["close"], p["valid"]
        if (type(valid) is not int or not 0 <= valid <= 24 or (close is None) != (valid == 0)
                or (close is not None and (type(close) is not Decimal or not close.is_finite() or close <= 0))):
            raise ValueError("Invalid close or hourly coverage")
        volume = p.get("volume")
        if volume is not None and p["market_code"] != "steam":
            raise ValueError("Unverified volume source")
        if volume is not None and (type(volume) is not int or volume < 0):
            raise ValueError("Invalid daily volume")


def liquidity(item, quotes, markets):
    """Use only fresh same-row USD pairs. No score for a missing side or crossed quote."""
    indexed = {q["market_code"]: q for q in quotes}
    if (len(indexed) != len(quotes) or not set(indexed).issubset(MARKETS)
            or any(q["market_hash_name"] != item for q in quotes)
            or len({q.get("checked_at") for q in quotes}) > 1):
        raise ValueError("Inconsistent quote evidence")
    eligible = {r["market_code"] for r in eligible_quotes(quotes)}
    if len({indexed[m]["batch_id"] for m in eligible}) > 1:
        raise ValueError("Different eligible batches")
    result = []
    for market in MARKETS:
        row = indexed.get(market, {})
        reason = row.get("freshness_status", "unavailable")
        bid, ask, spread, relative = None, None, None, None
        if market in eligible:
            ask = row["usable_ask"]
            value = row.get("bid")
            if market == "skinport":
                reason = "unsupported_bid"
            elif (row.get("bid_state") != "positive" or type(value) is not Decimal
                  or not value.is_finite() or value <= 0):
                reason = "missing_bid"
            elif value > ask:
                reason = "crossed"
            else:
                bid = value
                spread = ask - bid
                relative = 200 * spread / (ask + bid)
                reason = "paired"
        elif reason == "fresh":
            reason = "unavailable"
        points = markets.get(market, [])
        if points:
            validate_series(points)
            if points[0]["market_hash_name"] != item or points[0]["market_code"] != market:
                raise ValueError("Mismatched activity")
        reported = [p["volume"] for p in points[-7:] if p.get("volume") is not None]
        matched = [(float(abs(p["change_1d_pct"])), p["volume"]) for p in points[-30:]
                   if p.get("volume") is not None and p.get("change_1d_pct") is not None]
        association = None
        if len(matched) >= 10:
            moves, volumes = zip(*matched)
            if len(set(moves)) > 1 and len(set(volumes)) > 1:
                association = correlation(moves, volumes)
        result.append({
            "market_code": market, "reason": reason, "ask": ask, "bid": bid,
            "spread": spread, "relative_pct": relative,
            "reported_days": len(reported), "active_days": sum(v > 0 for v in reported) if reported else None,
            "volume": sum(reported) if reported else None,
            "volume_mean": Decimal(sum(reported)) / len(reported) if reported else None,
            "association": association, "paired_days": len(matched),
            "checked_at": row.get("checked_at"), "eligible_until": row.get("eligible_until"),
            "observed_at": row.get("observed_at"), "source_updated_at": row.get("source_updated_at"),
            "batch_id": row.get("batch_id"),
        })
    return result


def anomalies(points):
    """Compare today's change to a prior-only robust reference in percentage points."""
    validate_series(points)
    history, out = [], []
    for i, p in enumerate(points):
        previous = points[i - 1]["close"] if i else None
        price = p["close"]
        change = None if price is None or previous is None else (price - previous) * 100 / previous
        prior = [r for r in history[-REFERENCE_DAYS:] if r is not None]
        center = mad = threshold = flag = None
        if change is not None and len(prior) >= MIN_REFERENCE:
            center = median(prior)
            mad = median(abs(r - center) for r in prior)
            threshold = max(MIN_DEVIATION_PP, SCORE_LIMIT * MAD_MULTIPLIER * mad)
            flag = abs(change - center) >= threshold
        # Volume is independent corroboration. Require seven complete prior reports.
        recent = [r.get("volume") for r in points[max(0, i-7):i]]
        ratio = None
        if p.get("volume") is not None and len(recent) == 7 and None not in recent and sum(recent):
            ratio = Decimal(7 * p["volume"]) / sum(recent)
        out.append({**p, "change_pct": change, "center_pct": center, "mad_pp": mad,
                    "threshold_pp": threshold, "reference_count": len(prior), "flag": flag,
                    "volume_ratio": ratio})
        history.append(change)
    return out
