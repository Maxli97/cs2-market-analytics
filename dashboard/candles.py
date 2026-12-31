"""Daily closing prices from retained OpenSkin hourly summaries."""

from datetime import date
from decimal import Decimal, DecimalException, localcontext

from dashboard.trends import daily_trends
from src.audit_hourly_daily import _day as validate_day


def _closing_series(row):
    """Adapt valid closes to the sparse daily calendar without inventing prices."""
    if (not isinstance(row, dict) or not isinstance(row.get("samples"), dict)
            or type(row.get("first_day")) is not date or type(row.get("last_day")) is not date
            or not isinstance(row.get("daily_sha256"), str) or not row["daily_sha256"]):
        raise ValueError("Expected a dated candle series and archive digest")
    closes = {}
    with localcontext() as ctx:
        for key, bar in row["samples"].items():
            day = date.fromisoformat(key) if isinstance(key, str) else None
            if day is None or day.isoformat() != key or not row["first_day"] <= day <= row["last_day"]:
                raise ValueError("Candle date outside the snapshot or not YYYY-MM-DD")
            try:
                _, valid = validate_day(bar, ctx)
            except DecimalException as exc:
                raise ValueError("Invalid candle amount") from exc
            if valid:
                closes[key] = [bar["close"], None, None]
    return {**row, "samples": closes}


def candle_trends(rows, days, *, as_of=None):
    """Trend the last positive hourly price of each completed UTC date.

    Each day has equal weight. The hourly mean and coverage are evidence only.
    An empty date and a date with exclusively invalid hours both break the line.
    """
    if not isinstance(rows, (list, tuple)):
        raise ValueError("Expected candle SQL rows")
    closes = [_closing_series(row) for row in rows]
    points = daily_trends(closes, "provider", days, as_of=as_of)
    by_market = {row["market_code"]: row for row in rows}
    for point in points:
        row = by_market[point["market_code"]]
        bar = row["samples"].get(point["price_date"].isoformat(), {})
        point.update(source="candles", hours=bar.get("hours", 0), valid=bar.get("valid", 0))
        for field in ("open", "high", "low", "close", "mean"):
            point[field] = Decimal(bar[field]) if bar.get(field) is not None else None
        if "market_hash_name" in row:
            point["market_hash_name"] = row["market_hash_name"]
    return points


def compare_daily(points, provider_rows):
    """Left join the independent native series by market and exact UTC date."""
    native = daily_trends(provider_rows, "provider", 365)
    matches = {(p["market_code"], p["price_date"]): p for p in native if p["price"] is not None}
    item = provider_rows[0].get("market_hash_name") if provider_rows else None
    compared = []
    for point in points:
        if point["source"] != "candles" or (item is not None and point.get("market_hash_name", item) != item):
            raise ValueError("Expected candles for the same exact variant")
        match = matches.get((point["market_code"], point["price_date"]))
        price = match["price"] if match else None
        close = point["close"]
        delta = None
        if price is not None and close is not None:
            # Preserve even the least significant digit of a long exact quote.
            with localcontext() as ctx:
                ctx.prec = max(close.adjusted(), price.adjusted()) - min(
                    close.as_tuple().exponent, price.as_tuple().exponent) + 2
                delta = close - price
        receipt = {f"native_{key}": match.get(key) if match else None for key in (
            "revision", "request_id", "wire_sha256", "received_at", "daily_sha256")}
        compared.append({**point, **receipt, "native_price": price, "close_minus_native": delta})
    return compared
