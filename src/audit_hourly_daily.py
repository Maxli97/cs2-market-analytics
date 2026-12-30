"""Read-only verification of daily summaries retained from OpenSkin hourly batches.

Recompute each file digest and logical request ID. The original hourly wire is
discarded, so its recorded SHA-256 can only be checked for form and uniqueness.
"""

import argparse
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, DecimalException, localcontext
import gzip
import hashlib
import io
import json
import math
from pathlib import Path
import re
import zlib

from src.openskin_bulk import MARKETS
from src.openskin_catalog import load_catalog
from src.openskin_history import plan_history, request_id
from src.provider import MAX_BODY


_METRIC = "positive provider hourly USD prices grouped by UTC date"
_FIELDS = {"catalog", "request", "request_id", "wire_sha256", "wire_bytes", "seconds",
           "received_utc", "metric", "points", "valid", "days"}
_OHLC = ("open", "high", "low", "close")
_DAILY = {"hours", "valid", *_OHLC, "sum", "mean"}
_COUNT_KEYS = ("points", "valid", "daily_rows", "valid_days")
_MAX_FILE = 32 * 1024**2


class AuditError(ValueError):
    """Safe diagnostic without item names, prices or raw input."""


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise AuditError("Duplicate JSON key")
    return obj


def _read(path):
    sidecar = path.with_suffix(".gz.sha256")
    if path.stat().st_size > _MAX_FILE or sidecar.stat().st_size not in (65, 66):
        raise AuditError("Unexpected file or digest size")
    compressed = path.read_bytes()
    digest = hashlib.sha256(compressed).hexdigest().encode("ascii")
    if sidecar.read_bytes() not in (digest + b"\n", digest + b"\r\n"):
        raise AuditError("Daily archive digest mismatch")
    with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as stream:
        payload = stream.read(_MAX_FILE + 1)
    if len(payload) > _MAX_FILE:
        raise AuditError("Daily archive exceeds decoded limit")
    return json.loads(payload.decode("utf-8"), object_pairs_hook=_unique), len(compressed)


def _metadata(data, catalog, request, wire_hashes):
    if (not isinstance(data, dict) or data.keys() != _FIELDS or data["catalog"] != catalog.name
            or data["metric"] != _METRIC or data["request"] != request
            or data["request_id"] != request_id(request) or not isinstance(data["days"], dict)
            or data["days"].keys() != set(request["items"])):
        raise AuditError("Wrong catalog, request, metric or item set")
    digest = data["wire_sha256"]
    if (not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest)
            or digest in wire_hashes):
        raise AuditError("Invalid or reused source digest")
    wire_hashes.add(digest)
    received = datetime.fromisoformat(data["received_utc"])
    if (received.utcoffset() != timedelta(0) or received.date().isoformat() <= request["to"]
            or received > datetime.now(timezone.utc)):
        raise AuditError("Invalid UTC receipt time")
    seconds = data["seconds"]
    if (type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0
            or any(type(data[k]) is not int for k in ("points", "valid", "wire_bytes"))
            or not 1 <= data["wire_bytes"] <= MAX_BODY):
        raise AuditError("Invalid request statistics")
    return received


def _day(row, ctx):
    if not isinstance(row, dict) or row.keys() != _DAILY:
        raise AuditError("Unexpected daily fields")
    hours, valid = row["hours"], row["valid"]
    if (type(hours) is not int or type(valid) is not int
            or not 1 <= hours <= 24 or not 0 <= valid <= hours):
        raise AuditError("Invalid hourly counts")
    if not valid:
        if row["sum"] != "0" or any(row[k] is not None for k in (*_OHLC, "mean")):
            raise AuditError("Empty day contains a price")
        return hours, valid
    raw = (row["open"], row["high"], row["low"], row["close"], row["sum"], row["mean"])
    if not all(isinstance(v, str) for v in raw):
        raise AuditError("Amounts must be exact decimal strings")
    values = tuple(map(Decimal, raw))
    if any(not v.is_finite() or v <= 0 or str(v) != s for v, s in zip(values, raw)):
        raise AuditError("Invalid decimal value")
    opening, high, low, closing, total, mean = values
    if not low <= opening <= high or not low <= closing <= high:
        raise AuditError("Open or close outside daily range")
    # The sum retains the finest exponent of the positive samples. Reproduce
    # the original division precision, including repeating daily means.
    ctx.prec = max(34, high.adjusted() - total.as_tuple().exponent + 4)
    if mean != total / valid:
        raise AuditError("Mean disagrees with sum and valid hours")
    # Endpoints occupy separate hours except in singleton series. Each
    # additional extreme consumes another hour even on a sparse day.
    if valid == 1:
        if not opening == high == low == closing == total:
            raise AuditError("Invalid single-hour bar")
    else:
        required = [opening, closing]
        for extreme in (high, low):
            if extreme not in required:
                required.append(extreme)
        remaining = valid - len(required)
        base = sum(required)
        if remaining < 0 or not base + low * remaining <= total <= base + high * remaining:
            raise AuditError("Infeasible daily range or sum")
    return hours, valid


def _batch(data, stats, with_data, with_valid):
    points = valid = 0
    with localcontext() as ctx:
        for name, series in data["days"].items():
            if not isinstance(series, dict) or not series.keys() <= stats["by_date"].keys():
                raise AuditError("Invalid or out-of-window date")
            usable = 0
            for day, row in series.items():
                count, positive = _day(row, ctx)
                points += count
                valid += positive
                usable += positive > 0
                daily = stats["by_date"][day]
                daily["points"] += count
                daily["valid"] += positive
                daily["daily_rows"] += 1
                daily["valid_days"] += positive > 0
            with_data[name] += bool(series)
            with_valid[name] += bool(usable)
            stats["nonempty"] += bool(series)
            stats["with_valid"] += bool(usable)
            stats["all_dates_valid"] += usable == len(stats["by_date"])
    if (points, valid) != (data["points"], data["valid"]):
        raise AuditError("Hourly counts disagree with daily summaries")
    stats["files"] += 1
    stats["series"] += len(data["days"])
    stats["wire_bytes"] += data["wire_bytes"]


def _stats(dates):
    return {"files": 0, "series": 0, "nonempty": 0, "with_valid": 0, "all_dates_valid": 0,
            "daily_bytes": 0, "wire_bytes": 0,
            "by_date": {d: dict.fromkeys(_COUNT_KEYS, 0) for d in dates}}


def _summarize(stats):
    daily = stats["by_date"]
    for key in _COUNT_KEYS:
        stats[key] = sum(row[key] for row in daily.values())
    stats["empty"] = stats["series"] - stats["nonempty"]
    stats["missing_days"] = stats["series"] * len(daily) - stats["daily_rows"]
    stats["missing_dates"] = [d for d, row in daily.items() if not row["daily_rows"]]
    stats["dates_without_valid"] = [d for d, row in daily.items() if not row["valid_days"]]
    stats["nonpositive"] = stats["points"] - stats["valid"]


def audit(catalog, first, last, directory):
    """Rebuild the expected page plan and account for every variant in every market."""
    if not 0 <= (last - first).days < 30 or last >= datetime.now(timezone.utc).date():
        raise AuditError("Expected 1–30 closed UTC dates")
    catalog, directory = Path(catalog), Path(directory)
    names = [item["name"] for item in load_catalog(catalog)]
    if not names or len(set(names)) != len(names):
        raise AuditError("Empty or duplicate catalog")
    names.sort(key=lambda name: hashlib.sha256(name.encode("utf-8")).digest())
    pages = (len(names) + 499) // 500
    if {p.name for p in directory.glob("page-*")} != {f"page-{i:05d}" for i in range(pages)}:
        raise AuditError("Missing or extra pages")
    dates = [(first + timedelta(days=i)).isoformat() for i in range((last - first).days + 1)]
    markets = {market: _stats(dates) for market in MARKETS}
    expected = {market + ".daily.json.gz" + suffix for market in MARKETS for suffix in ("", ".sha256")}
    with_data, with_valid = Counter(), Counter()
    receipts, wire_hashes = [], set()
    for page in range(pages):
        folder = directory / f"page-{page:05d}"
        if folder.is_symlink() or not folder.is_dir() or {p.name for p in folder.iterdir()} != expected:
            raise AuditError(f"Unexpected file set on page {page}")
        group = names[page * 500:(page + 1) * 500]
        for market, stats in markets.items():
            request, = plan_history(group, market, "hourly", dates[0], dates[-1])
            try:
                data, size = _read(folder / (market + ".daily.json.gz"))
                receipts.append(_metadata(data, catalog, request, wire_hashes))
                _batch(data, stats, with_data, with_valid)
                stats["daily_bytes"] += size
            except AuditError as exc:
                raise AuditError(f"Page {page} {market}: {exc}") from None
            except (OSError, EOFError, ValueError, TypeError, DecimalException, OverflowError,
                    RecursionError, zlib.error) as exc:
                raise AuditError(f"Page {page} {market}: malformed archive ({type(exc).__name__})") from None

    total = _stats(dates)
    for stats in markets.values():
        for key in total.keys() - {"by_date"}:
            total[key] += stats[key]
        for day in dates:
            for key in _COUNT_KEYS:
                total["by_date"][day][key] += stats["by_date"][day][key]
        _summarize(stats)
    _summarize(total)
    return {"first": dates[0], "last": dates[-1], "pages": pages, "catalog_items": len(names),
            "items_with_data": sum(bool(n) for n in with_data.values()),
            "items_with_valid_data": sum(bool(n) for n in with_valid.values()),
            "items_all_markets": sum(n == len(MARKETS) for n in with_data.values()),
            "items_valid_all_markets": sum(n == len(MARKETS) for n in with_valid.values()),
            "first_received_utc": min(receipts).isoformat(), "last_received_utc": max(receipts).isoformat(),
            "totals": total, "markets": markets}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog", type=Path)
    parser.add_argument("first", type=date.fromisoformat)
    parser.add_argument("last", type=date.fromisoformat)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--by-date", action="store_true", help="Include daily counts for every market")
    args = parser.parse_args(argv)
    try:
        result = audit(args.catalog, args.first, args.last, args.directory)
    except AuditError as exc:
        parser.exit(1, f"Audit failed: {exc}\n")
    except (OSError, ValueError, KeyError, TypeError, EOFError, zlib.error):
        parser.exit(1, "Audit failed: invalid catalog or archive directory\n")
    if not args.by_date:
        for stats in [result["totals"], *result["markets"].values()]:
            stats.pop("by_date")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
