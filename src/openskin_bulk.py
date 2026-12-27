"""Validate the current-price envelope without discarding raw source fields."""

from datetime import datetime, timezone
import math

MARKETS = ("steam", "skinport", "buff", "youpin", "csfloat")
PRICE_FIELDS = ("ask", "bid", "highest_bid", "median", "mean", "max_ask", "suggested_price", "base_price")


def utc_timestamp(value):
    """Parse an explicit timezone; source strings themselves remain unchanged."""
    if not isinstance(value, str):
        raise ValueError("Expected an ISO timestamp string")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Invalid ISO timestamp: {value!r}") from exc
    if parsed.tzinfo is None:
        raise ValueError("Timestamp must have a timezone")
    return parsed.astimezone(timezone.utc)


def validate_bulk(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
        raise ValueError("Expected a bulk envelope with a data object")
    data, count = payload["data"], payload.get("count")
    if type(count) is not int or count <= 0 or count != len(data):
        raise ValueError("Bulk count must match a nonempty data object")
    utc_timestamp(payload.get("updated_at"))
    counts = dict.fromkeys(MARKETS, 0)
    for name, row in data.items():
        if not isinstance(name, str) or not name.strip() or not isinstance(row, dict):
            raise ValueError("Expected nonempty item names and item objects")
        if row.get("updated_at") is not None:
            utc_timestamp(row["updated_at"])
        for market in MARKETS:
            quote = row.get(market)
            if quote is None:
                continue
            if not isinstance(quote, dict):
                raise ValueError(f"{name}: {market} must be an object or null")
            counts[market] += 1
            if quote.get("updated_at") is not None:
                utc_timestamp(quote["updated_at"])
            for field in PRICE_FIELDS:
                value = quote.get(field)
                if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)):
                    raise ValueError(f"{name}: {market}.{field} must be finite numeric or null")
    return {"count": count, "source_updated_at": payload["updated_at"], "market_objects": counts}
