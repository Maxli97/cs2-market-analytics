"""Calendar-based daily trends for one exact variant from one read-only tool."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from statistics import stdev

from src.openskin_bulk import MARKETS
from dashboard.year_history import LABEL as ANNUAL_LABEL


LOOKBACK_DAYS = 29  # MA30 includes the current point and 29 previous UTC dates.
_DAY = timedelta(days=1)
_RECEIPT = ("request_id", "wire_sha256", "received_at", "daily_sha256")


def daily_lineage(row):
    """Expand effective UTC dates independently of the visible chart window."""
    first, last = row["first_day"], row["last_day"]
    annual = row.get("archive_label") == ANNUAL_LABEL
    if not 0 <= (last - first).days < (365 if annual else 30):
        raise ValueError("Invalid lineage window")
    changes = row.get("lineage")
    fields = _RECEIPT if "daily_sha256" in row else _RECEIPT[:3]
    if changes is None or changes == {}:
        current = {key: row.get(key) for key in fields}
        changes = {}
    else:
        if not isinstance(changes, dict):
            raise ValueError("Expected dated receipt metadata")
        # A sparse calendar can begin before the first documented receipt.
        current = dict.fromkeys(fields)
    schedule = {}
    for key, receipt in changes.items():
        start = date.fromisoformat(key) if isinstance(key, str) else None
        if (start is None or start.isoformat() != key or not isinstance(receipt, list)
                or len(receipt) != 4 or not all(isinstance(x, str) and x for x in receipt[:2])
                or not isinstance(receipt[2], (str, datetime))
                or (receipt[3] is not None and not isinstance(receipt[3], str))):
            raise ValueError("Invalid daily receipt")
        schedule[start] = dict(zip(_RECEIPT, receipt))
    if annual:
        # The merged archive maps receipts to exact dates, not to intervals.
        # Never attribute a gap to the preceding receipt.
        return {first + i * _DAY: schedule.get(first + i * _DAY, dict.fromkeys(fields))
                for i in range((last-first).days + 1)}
    result = {}
    day = first
    for start in sorted(schedule):
        while day < start and day <= last:
            result[day] = current.copy()
            day += _DAY
        current = schedule[start]
    while day <= last:
        result[day] = current.copy()
        day += _DAY
    return result


def _amount(value):
    if type(value) not in (Decimal, int, str):
        raise ValueError("Expected an exact decimal amount")
    try:
        amount = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError("Malformed decimal amount") from exc
    if not amount.is_finite():
        raise ValueError("Expected a finite amount")
    return amount


def _provider(rows, today):
    series, lineage = {}, {}
    snapshot = rows[0].get("first_day"), rows[0].get("last_day"), rows[0].get("revision")
    for row in rows:
        market = row["market_code"]
        first, last, revision = row.get("first_day"), row.get("last_day"), row.get("revision")
        limit = 365 if row.get("archive_label") == ANNUAL_LABEL else 30
        if (type(first) is not date or type(last) is not date or last >= today
                or not 0 <= (last - first).days < limit or type(revision) is not int or revision < 1):
            raise ValueError("Expected a closed revision within its validated date range")
        if snapshot != (first, last, revision):
            raise ValueError("Cannot combine different provider snapshots")
        if market in series or not isinstance(row.get("samples"), dict):
            raise ValueError("Expected one sparse series per market")
        lineage[market] = {
            day: {"first_day": first, "last_day": last, "revision": revision, **receipt}
            for day, receipt in daily_lineage(row).items()
        }
        points = series[market] = {}
        for key, sample in row["samples"].items():
            if not isinstance(key, str) or not isinstance(sample, list) or len(sample) != 3:
                raise ValueError("Malformed daily provider sample")
            day = date.fromisoformat(key)
            if day.isoformat() != key or not first <= day <= last:
                raise ValueError("Provider date outside the snapshot or not YYYY-MM-DD")
            if any(v is not None and (type(v) is not int or v < 0) for v in sample[1:]):
                raise ValueError("Invalid provider volume")
            points[day] = {"raw_price": _amount(sample[0]), "volume": sample[1],
                           "volume_24h": sample[2]}
    return series, lineage, snapshot[0], snapshot[1]


def _observed(rows):
    series = {}
    for row in rows:
        day = row.get("price_date")
        points = series.setdefault(row["market_code"], {})
        if type(day) is not date or day in points:
            raise ValueError("Expected one UTC date per market observation")
        valid, total = row.get("valid_sample_count"), row.get("observed_sample_count")
        if type(valid) is not int or type(total) is not int or total <= 0 or not 0 <= valid <= total:
            raise ValueError("Invalid observed sample counts")
        if "missing_sample_count" in row or "invalid_sample_count" in row:
            missing, invalid = row.get("missing_sample_count"), row.get("invalid_sample_count")
            if (type(missing) is not int or type(invalid) is not int or min(missing, invalid) < 0
                    or valid + missing + invalid != total):
                raise ValueError("Inconsistent observed sample counts")
        mean = row.get("mean_observed_ask")
        if mean is not None:
            mean = _amount(mean)
        if (valid and (mean is None or mean <= 0)) or (not valid and mean is not None):
            raise ValueError("Observed mean must be positive exactly when valid asks exist")
        # Older daily_prices results may expose only the SQL mean and count.
        implied_sum = mean * valid if valid else Decimal(0)
        ask_sum = _amount(row["ask_sum"]) if "ask_sum" in row else implied_sum
        if (valid and ask_sum <= 0) or (not valid and ask_sum != 0):
            raise ValueError("Inconsistent observed ask sum")
        # PostgreSQL rounds numeric division to the returned mean's scale.
        if valid and abs(implied_sum - ask_sum) * 2 > Decimal(valid).scaleb(mean.as_tuple().exponent):
            raise ValueError("Observed sum disagrees with the daily mean")
        points[day] = {
            "raw_price": mean, "ask_sum": ask_sum, "valid_sample_count": valid,
            "observed_sample_count": total, "first_observed_at": row.get("first_observed_at"),
            "last_observed_at": row.get("last_observed_at"),
        }
    return series


def _mean(run, length):
    if len(run) < length:
        return None
    window = run[-length:]
    return sum(amount for amount, _ in window) / sum(weight for _, weight in window)


def _change(price, previous):
    if price is None or previous is None:
        return None
    return (price - previous) * 100 / previous


def _market_trends(market, points, source, first, last, lineage):
    observed = source == "observed"
    gap = ({"valid_sample_count": 0, "observed_sample_count": 0,
            "first_observed_at": None, "last_observed_at": None} if observed else
           {"valid_sample_count": None, "observed_sample_count": None,
            "volume": None, "volume_24h": None})
    prices = {day: p["raw_price"] for day, p in points.items()
              if p["raw_price"] is not None and p["raw_price"] > 0}
    run, returns = [], []
    segment = 0
    day = first - timedelta(days=LOOKBACK_DAYS)
    while day <= last:
        price = prices.get(day)
        point = points.get(day, {})
        daily_change = _change(price, prices.get(day - _DAY))
        if price is None:
            run.clear()
            returns.clear()
        else:
            if not run:
                segment += 1
            run.append((point["ask_sum"], point["valid_sample_count"]) if observed else (price, 1))
            if daily_change is not None:
                returns.append(daily_change)
        if day >= first:
            yield {
                **lineage.get(day, {}), **gap, "raw_price": None, **point,
                "market_code": market, "price_date": day, "source": source,
                "price": price, "ma7": _mean(run, 7), "ma30": _mean(run, 30),
                "change_1d_pct": daily_change, "change_7d_pct": _change(price, prices.get(day - 7 * _DAY)),
                "volatility_7d_pct": stdev(returns[-7:]) if len(returns) >= 7 else None,
                "segment": segment,
            }
        day += _DAY


def daily_trends(rows, source, days, *, as_of=None):
    """Return ascending daily points per market, including explicit calendar gaps.

    Supply a single provider_daily snapshot or daily_prices with 29 extra days
    for warm-up. as_of is the current UTC date, excluded from all metrics.
    Price changes use exact endpoints. Rolling means and sample volatility
    require uninterrupted positive prices. Observed means weight valid asks.
    """
    today = datetime.now(timezone.utc).date() if as_of is None else as_of
    if type(today) is not date or type(days) is not int or not 1 <= days <= 365:
        raise ValueError("Expected a UTC date and 1–365 visible calendar days")
    if source not in ("observed", "provider"):
        raise ValueError("Unknown daily series source")
    if not isinstance(rows, (list, tuple)):
        raise ValueError("Expected daily SQL rows")
    if not rows:
        return []
    if any(not isinstance(row, dict) or row.get("market_code") not in MARKETS for row in rows):
        raise ValueError("Unknown daily series market")
    if any(row.get("market_hash_name") != rows[0].get("market_hash_name") for row in rows):
        raise ValueError("Cannot combine different variants")
    if source == "provider":
        series, lineage, start, last = _provider(rows, today)
        first = max(start, last - (days - 1) * _DAY)
    else:
        series, lineage = _observed(rows), {}
        first, last = today - days * _DAY, today - _DAY
    return [point for market in sorted(series)
            for point in _market_trends(market, series[market], source, first, last, lineage.get(market, {}))]
