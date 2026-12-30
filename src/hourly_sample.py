"""Sample one public hourly batch per market. Persist only daily summaries and lineage."""
import argparse
from datetime import date, datetime, timezone
from decimal import Decimal, localcontext
import gzip
import hashlib
import json
from pathlib import Path
import time

from src.openskin_bulk import MARKETS
from src.openskin_catalog import load_catalog
from src.openskin_history import plan_history, request_id, validate_history
from src.provider import fetch


def daily_rollup(request, wire):
    """Compute UTC daily OHLC and a sample mean from positive provider USD prices."""
    first, last = (date.fromisoformat(request[key]) for key in ("from", "to"))
    if request["interval"] != "hourly" or not 0 <= (last - first).days < 30:
        raise ValueError("Expected 1–30 dates of hourly history")
    return rollup_validated(request, validate_history(request, wire))


def rollup_validated(request, batch):
    """Reduce already-scoped, validated hourly points. Never persist the wire."""
    if request["interval"] != "hourly" or batch["request_id"] != request_id(request):
        raise ValueError("Expected matching hourly evidence")
    grouped = {name: {} for name in request["items"]}
    for point in batch["rows"]:
        stamp = datetime.fromisoformat(point["source_bucket_utc"])
        if stamp.minute or stamp.second or stamp.microsecond:
            raise ValueError("Expected a UTC hour boundary")
        day = grouped[point["market_hash_name"]].setdefault(stamp.date().isoformat(), {})
        day[stamp.hour] = Decimal(point["history_price_usd"])

    total_valid = 0
    for series in grouped.values():
        for key, prices in series.items():
            valid = [price for _, price in sorted(prices.items()) if price > 0]
            total_valid += len(valid)
            with localcontext() as ctx:
                # Enough places for the exact sum of at most 24 finite prices.
                if valid:
                    ctx.prec = max(34, max(v.adjusted() for v in valid)
                                   - min(v.as_tuple().exponent for v in valid) + 4)
                total = sum(valid, Decimal(0))
                series[key] = {
                    "hours": len(prices), "valid": len(valid),
                    "open": str(valid[0]) if valid else None,
                    "high": str(max(valid)) if valid else None,
                    "low": str(min(valid)) if valid else None,
                    "close": str(valid[-1]) if valid else None,
                    "sum": str(total), "mean": str(total / len(valid)) if valid else None,
                }
    return {"days": grouped, "points": len(batch["rows"]), "valid": total_valid,
            "request_id": batch["request_id"], "wire_sha256": batch["wire_sha256"]}


def _encode(data):
    body = json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")
    return gzip.compress(body, compresslevel=6, mtime=0)


def catalog_order(catalog):
    names = [item["name"] for item in load_catalog(catalog)]
    return sorted(names, key=lambda n: hashlib.sha256(n.encode("utf-8")).digest())


def read_daily(body, req, catalog):
    data = json.loads(gzip.decompress(body))
    if (data["request_id"] != request_id(req) or data["request"] != req
            or set(data["days"]) != set(req["items"]) or data["catalog"] != catalog.name):
        raise ValueError("Different sample in this output directory")
    return data


def collect_daily(req, catalog, transport):
    started = time.monotonic()
    wire = transport(req)
    received = datetime.now(timezone.utc).isoformat()
    result = daily_rollup(req, wire)
    return {**result, "request": req, "catalog": catalog.name, "received_utc": received,
            "wire_bytes": len(wire), "seconds": round(time.monotonic() - started, 3),
            "metric": "positive provider hourly USD prices grouped by UTC date"}


def sample(catalog, first, last, output, *, count=500, transport=fetch, sleep=time.sleep):
    """Deterministic, bounded sample. A matching completed checkpoint requires no network."""
    if (type(count) is not int or not 1 <= count <= 500
            or not 0 <= (last - first).days < 30 or last >= datetime.now(timezone.utc).date()):
        raise ValueError("Expected 1–500 names and 1–30 completed UTC dates")
    names = catalog_order(catalog)
    if count > len(names):
        raise ValueError("Not enough catalog names")
    chosen = names[:count]
    output.mkdir(parents=True, exist_ok=True)
    summary = {}
    for market in MARKETS:
        req, = plan_history(chosen, market, "hourly", first.isoformat(), last.isoformat())
        path = output / (market + ".daily.json.gz")
        if path.exists():
            data = read_daily(path.read_bytes(), req, catalog)
        else:
            sleep(2)
            data = collect_daily(req, catalog, transport)
            with path.open("xb") as stream:
                stream.write(_encode(data))
        series = list(data["days"].values())
        stats = {k: data[k] for k in ("points", "valid", "wire_bytes", "seconds")}
        stats.update(items=len(chosen), nonempty=sum(bool(s) for s in series),
                     dates=len({key for s in series for key in s}), daily_rows=sum(map(len, series)),
                     daily_bytes=path.stat().st_size)
        summary[market] = stats
        print(market, json.dumps(stats), flush=True)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog", type=Path)
    parser.add_argument("first", type=date.fromisoformat)
    parser.add_argument("last", type=date.fromisoformat)
    parser.add_argument("output", type=Path)
    parser.add_argument("--count", type=int, default=500)
    args = parser.parse_args()
    sample(args.catalog, args.first, args.last, args.output, count=args.count)
