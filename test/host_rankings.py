"""Run python -m test.host_rankings with the restricted dashboard credentials."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from time import perf_counter

from dashboard.rankings import compare_markets, rankings
from dashboard.sql_tools import ReadOnlyTools
from dashboard.trends import daily_lineage


class _PlanReader(ReadOnlyTools):
    def _query(self, sql, params=()):
        return super()._query("EXPLAIN (FORMAT JSON) " + sql, params)


def _indexes(node):
    if "Index Name" in node:
        yield node["Index Name"]
    for child in node.get("Plans", ()):
        yield from _indexes(child)


def _require(condition, label):
    if not condition:
        raise AssertionError(label)


def _check_prices(row, start, end, field):
    _require(start > 0 and end > 0 and row[field + "_usd"] == end - start, "price difference")
    expected = 100 * (end - start) / start
    # PostgreSQL numeric division and Python Decimal can retain different scales.
    _require(abs(row[field + "_pct"] - expected) <= abs(expected) * Decimal("1e-15"), "percentage")


def _check_live(tools, row):
    quotes = tools.latest_prices(row["market_hash_name"])
    _require(quotes, "missing latest item")
    checked = quotes[0]["checked_at"]
    _require(row["checked_at"] <= row["eligible_until"], "expired at ranking time")
    # Separate read-only statements have separate clocks. Retry the full
    # ranking if a deadline, batch or future-time tolerance changed in between.
    current = [q for q in quotes if q["present_in_latest_batch"]]
    if checked > row["eligible_until"] or not current:
        return False
    if any(q["batch_id"] != row["batch_id"] for q in current):
        return False
    if any(max(q["observed_at"], q["source_updated_at"]) > row["checked_at"] + timedelta(minutes=5)
           for q in current if q["usable_ask"] is not None):
        return False
    reference = compare_markets(quotes)
    _require(reference is not None, "missing comparable asks")
    _require(all(row[key] == value for key, value in reference.items()
                 if key not in ("checked_at", "spread_pct")), "latest evidence")
    _check_prices(row, reference["low_ask"], reference["high_ask"], "spread")
    return True


def _check_history(tools, row):
    snapshot = next(q for q in tools.candle_daily(row["market_hash_name"])
                    if q["market_code"] == row["market_code"])
    if snapshot["revision"] != row["revision"]:
        return False
    _require(all(row[key] == snapshot[key] for key in
                 ("request_id", "wire_sha256", "daily_sha256", "received_at")), "candle lineage")
    end = snapshot["last_day"]
    start = end - timedelta(days=7)
    _require(snapshot["first_day"] <= start < end < datetime.now(timezone.utc).date(), "closed UTC dates")
    receipts = daily_lineage(snapshot)
    for field in ("request_id", "wire_sha256"):
        _require(row["start_" + field] == receipts[start][field], "start receipt")
        _require(row[field] == receipts[end][field], "end receipt")
    for key, day in (("start", start), ("end", end)):
        _require(row[key + "_date"] == day, "endpoint date")
        bar = snapshot["samples"][day.isoformat()]
        _require(1 <= bar["valid"] <= bar["hours"] <= 24, "invalid hour counts")
        _require(row[key + "_valid_hours"] == bar["valid"] and row[key + "_hours"] == bar["hours"],
                 "endpoint coverage")
        _require(row[key + "_price"] == Decimal(bar["close"]), "endpoint close")
    _check_prices(row, row["start_price"], row["end_price"], "change")
    return True


def _check_ranking(tools, kind):
    live = kind in ("cheapest", "spread")
    verify = _check_live if live else _check_history
    for attempt in range(2):
        started = perf_counter()
        rows = rankings(tools, kind)
        elapsed = perf_counter() - started
        _require(len(rows) <= 20, "row limit")
        keys = [(r["market_hash_name"], r.get("market_code")) for r in rows]
        _require(len(set(keys)) == len(keys), "duplicate rank")
        if live:
            _require(len({(r["batch_id"], r["checked_at"]) for r in rows}) <= 1, "mixed live batch")
            _require(all(2 <= r["market_count"] <= 5 for r in rows), "market count")
            scores = [r["low_ask"] if kind == "cheapest" else -r["spread_pct"] for r in rows]
        else:
            _require(len({(r["revision"], r["end_date"]) for r in rows}) <= 1, "mixed snapshot")
            _require(all(r["end_date"] - r["start_date"] == timedelta(days=7) for r in rows),
                     "wrong date interval")
            _require(all(1 <= r[k + "_valid_hours"] <= r[k + "_hours"] <= 24
                         for r in rows for k in ("start", "end")), "invalid coverage")
            scores = [r["change_pct"] if kind == "losers" else -r["change_pct"] for r in rows]
            _require(all(score < 0 for score in scores), "wrong direction")
        ordering = list(zip(scores, keys))
        _require(ordering == sorted(ordering), "order including ties")
        if all(verify(tools, row) for row in rows[:2]):
            break
    else:
        raise AssertionError("evidence changed twice")
    plan = rankings(_PlanReader(), kind)[0]["QUERY PLAN"][0]["Plan"]
    names = sorted(set(_indexes(plan)))
    dates = "" if live or not rows else f" start={rows[0]['start_date']} end={rows[0]['end_date']}"
    print(f"PASS {kind}{dates} rows={len(rows)} seconds={elapsed:.3f} verified={min(2, len(rows))} "
          f"retries={attempt} index_scan={bool(names)} indexes={','.join(names) or '-'}", flush=True)


def check():
    tools = ReadOnlyTools()
    for kind in ("cheapest", "spread", "gainers", "losers"):
        try:
            _check_ranking(tools, kind)
        except Exception as error:
            # Database exceptions may contain bound values. Only print known labels.
            detail = str(error) if isinstance(error, AssertionError) else type(error).__name__
            raise SystemExit(f"FAIL {kind} {detail}") from None


if __name__ == "__main__":
    check()
