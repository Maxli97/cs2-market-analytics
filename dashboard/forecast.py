"""Small-sample, direct-horizon close forecasts with paired walk-forward evaluation."""
from datetime import date
from decimal import Decimal
import math
from statistics import fmean, pstdev, stdev

from dashboard.market_analysis import DAY, validate_series


HORIZONS = (1, 7)
MIN_TRAIN = 8
MIN_TEST = 3


def _features(points):
    """Four consecutive closes, three log returns and optional native daily volume."""
    rows = []
    for i, point in enumerate(points):
        prices = [p["close"] for p in points[max(0, i-3):i + 1]]
        if len(prices) < 4 or None in prices:
            rows.append(None)
            continue
        changes = [math.log(float(b / a)) for a, b in zip(prices, prices[1:])]
        count = point.get("volume")
        rows.append((changes[-1], fmean(changes), stdev(changes),
                     None if count is None else math.log1p(count)))
    return rows


def _ridge(features, targets, query):
    """Primal ridge with a fixed penalty of one per observation, including the bias.

    Cholesky is bounded to a 4x4 or 5x5 positive definite system. Fit scales
    on the training rows only. A constant input column contributes nothing.
    """
    size = len(features)
    scales = [(fmean(col), pstdev(col)) for col in zip(*features)]

    def transform(row):
        return [1.0] + [max(-3.0, min(3.0, (v - mean) / scale)) if scale > 1e-12 else 0.0
                        for v, (mean, scale) in zip(row, scales)]

    def dot(a, b):
        return math.fsum(x*y for x, y in zip(a, b))

    columns = list(zip(*(transform(row) for row in features)))
    n = len(columns)
    lower = [[0.0] * n for _ in columns]
    for i, col in enumerate(columns):
        for j in range(i + 1):
            value = dot(col, columns[j]) - dot(lower[i][:j], lower[j][:j])
            lower[i][j] = math.sqrt(value + size) if i == j else value / lower[j][j]
    intermediate = []
    for i, col in enumerate(columns):
        intermediate.append((dot(col, targets) - dot(lower[i], intermediate)) / lower[i][i])
    beta = [0.0] * n
    for i in reversed(range(n)):
        residual = intermediate[i] - math.fsum(lower[j][i] * beta[j] for j in range(i+1, n))
        beta[i] = residual / lower[i][i]
    raw = dot(transform(query), beta)
    # Prevent extrapolation beyond the observed target range extended to include persistence.
    return max(min(0.0, min(targets)), min(raw, max(0.0, max(targets))))


def _at(points, features, origin, horizon):
    """Predict without touching any close or volume after the simulated origin."""
    example = features[origin]
    known = [j for j in range(origin - horizon + 1)
             if features[j] is not None and points[j + horizon]["close"] is not None]
    result = {"origin": points[origin]["price_date"], "target": points[origin]["price_date"] + horizon * DAY,
              "origin_close": points[origin]["close"], "origin_hours": points[origin]["valid"],
              "train_count": len(known), "uses_volume": False, "estimate": None, "reason": None}
    if example is None:
        result["reason"] = "gap"
    elif len(known) < MIN_TRAIN:
        result["reason"] = "training"
    else:
        volume = example[-1] is not None and all(features[j][-1] is not None for j in known)
        width = 4 if volume else 3
        x = [features[j][:width] for j in known]
        y = [math.log(float(points[j+horizon]["close"] / points[j]["close"])) for j in known]
        prediction = _ridge(x, y, example[:width])
        result["uses_volume"] = volume
        result["estimate"] = result["origin_close"] * Decimal(str(math.exp(prediction)))
    return result


def score(pairs):
    """USD errors for the same origins and targets. The baseline holds the origin close."""
    if not pairs:
        return None
    result = {"count": len(pairs)}
    for label, key in (("model", "estimate"), ("baseline", "origin_close")):
        residuals = [p[key] - p["actual"] for p in pairs]
        result[label + "_mae"] = sum(abs(r) for r in residuals) / len(pairs)
        result[label + "_rmse"] = (sum(r*r for r in residuals) / len(pairs)).sqrt()
    result["direction_hits"] = sum(
        p["estimate"].compare(p["origin_close"]) == p["actual"].compare(p["origin_close"])
        for p in pairs)
    return result


def forecast(points, horizon, today, *, origins=None):
    """Replay, then refit at the end. An optional origin set limits scoring, never training."""
    if type(horizon) is not int or horizon not in HORIZONS or type(today) is not date:
        raise ValueError("Expected a 1- or 7-day horizon and a UTC date")
    validate_series(points)
    if points[-1]["price_date"] >= today:
        raise ValueError("A forecast may only read closed UTC dates")
    features = _features(points)
    pairs = []
    for i in range(len(points) - horizon):
        if origins is not None and points[i]["price_date"] not in origins:
            continue
        if points[i + horizon]["close"] is None:
            continue
        row = _at(points, features, i, horizon)
        target = points[i + horizon]
        if row["estimate"] is not None and target["close"] is not None:
            pairs.append({**row, "actual": target["close"], "target_hours": target["valid"],
                          "origin_request": points[i].get("request_id"),
                          "target_request": target.get("request_id")})
    current = _at(points, features, len(points) - 1, horizon)
    if current["origin"] != today - DAY:
        current.update(reason="stale", estimate=None)
    elif current["estimate"] is not None and len(pairs) < MIN_TEST:
        current.update(reason="evaluation", estimate=None)
    return {"horizon": horizon, "current": current, "scores": score(pairs), "pairs": pairs}


def compare_windows(points, horizon, today, *, full_replay=True):
    """The original 30-date model and the longer model share the same corrected tail."""
    short = forecast(points[-30:], horizon, today)
    origins = {p["origin"] for p in short["pairs"]}
    long = (forecast(points, horizon, today, origins=None if full_replay else origins)
            if len(points) > 30 else short)
    common = [p for p in long["pairs"] if p["origin"] in origins]
    keys = ("origin", "target", "origin_close", "actual", "origin_request", "target_request")
    if len(common) != len(short["pairs"]) or any(
            any(a[k] != b[k] for k in keys) for a, b in zip(short["pairs"], common)):
        raise ValueError("Historical evaluation targets are not matched")
    return {"long": long, "short": short, "common": common, "common_scores": score(common)}


def reduction(old, new):
    """Positive is a reduction in error. A zero denominator has no relative change."""
    return None if not old else (old - new) * 100 / old
