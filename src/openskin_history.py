"""Offline planning and validation for OpenSkin v1 history, separate from live asks."""

from datetime import date
from decimal import Decimal
import gzip
import io
import json

from src.collect_openskin import digest
from src.openskin_bulk import MARKETS, utc_timestamp
from src.openskin_raw import MAX_JSON_BYTES, MAX_WIRE_BYTES, _invalid_constant, _unique_object


def _day(value):
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError("Expected an inclusive calendar date YYYY-MM-DD")
    return date.fromisoformat(value)


def plan_history(names, market, interval, first, last, batch_size=500):
    """Return stable request bodies only. Network access and retries are deliberately absent."""
    if market not in MARKETS or interval not in ("10min", "hourly", "daily"):
        raise ValueError("Unknown marketplace or interval")
    if type(batch_size) is not int or not 1 <= batch_size <= 500 or _day(first) > _day(last):
        raise ValueError("Invalid batch size or inverted date range")
    if isinstance(names, (str, bytes)):
        raise ValueError("Expected item names")
    items = list(names)
    if not items or any(not isinstance(name, str) or not name.strip() for name in items):
        raise ValueError("Missing item identity")
    if len(items) != len(set(items)):
        raise ValueError("Duplicate item identity")
    items.sort()
    return [{"items": items[i:i + batch_size], "marketplace": market, "interval": interval,
             "from": first, "to": last} for i in range(0, len(items), batch_size)]


def validate_history(request, wire):
    """Validate all items and points before returning evidence for a saved batch."""
    plans = plan_history(request["items"], request["marketplace"], request["interval"],
                         request["from"], request["to"])
    if len(plans) != 1 or set(request) != set(plans[0]):
        raise ValueError("Expected a single, explicit request without extra filters")
    if len(wire) > MAX_WIRE_BYTES:
        raise ValueError("History response exceeds wire limit")
    body = wire
    if wire.startswith(b"\x1f\x8b"):
        with gzip.GzipFile(fileobj=io.BytesIO(wire)) as stream:
            body = stream.read(MAX_JSON_BYTES + 1)
    if len(body) > MAX_JSON_BYTES:
        raise ValueError("History response exceeds decoded limit")
    payload = json.loads(body.decode("utf-8"), parse_float=Decimal, object_pairs_hook=_unique_object,
                         parse_constant=_invalid_constant)
    if not isinstance(payload, dict) or any(payload.get(key) != request[key]
                                           for key in ("marketplace", "interval", "from", "to")):
        raise ValueError("History response scope differs from the request")
    data = payload.get("data")
    if (not isinstance(data, dict) or set(data) != set(request["items"])
            or type(payload.get("count")) is not int or payload["count"] != len(data)):
        raise ValueError("Incomplete or unexpected item set")
    rows, empty = [], []
    for name in plans[0]["items"]:
        points = data[name]
        if not isinstance(points, list):
            raise ValueError("History series must be an array")
        if not points:
            empty.append(name)
        seen = set()
        for point in points:
            if not isinstance(point, dict):
                raise ValueError("Invalid history point")
            timestamp = utc_timestamp(point.get("timestamp"))
            if timestamp in seen or not request["from"] <= timestamp.date().isoformat() <= request["to"]:
                raise ValueError("Duplicate or out-of-range UTC bucket")
            seen.add(timestamp)
            price = point.get("price")
            if type(price) not in (int, Decimal) or not Decimal(price).is_finite():
                raise ValueError("History price must be an exact number")
            for field in ("volume", "volume_24h"):
                volume = point.get(field)
                if volume is not None and (type(volume) is not int or volume < 0):
                    raise ValueError("Invalid historical volume")
            rows.append({"market_hash_name": name, "market_code": request["marketplace"],
                         "interval": request["interval"], "source_bucket_utc": timestamp.isoformat(),
                         "source_timestamp_raw": point["timestamp"], "history_price_usd": str(price),
                         "volume": point.get("volume"), "volume_24h": point.get("volume_24h")})
    return {"request_id": request_id(plans[0]), "wire_sha256": digest(wire), "empty_items": empty, "rows": rows}


def request_id(plan):
    return digest(json.dumps(plan, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode())
