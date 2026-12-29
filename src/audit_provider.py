"""Read-only provider reconciliation. Never request new prices or change a checkpoint."""
import argparse
from collections import Counter
from datetime import timedelta
from decimal import Decimal
import json
import os

from src.openskin_bulk import MARKETS
from src.openskin_history import plan_history, validate_history


def reconcile_batch(request, wire, metadata, stored):
    """Compare all stored day keys, amounts and both volumes with the saved wire."""
    evidence = validate_history(request, wire)
    if metadata != (evidence["request_id"], evidence["wire_sha256"],
                    len(evidence["rows"]), len(evidence["empty_items"])):
        raise ValueError("Request, wire or count mismatch")
    if set(stored) != set(request["items"]):
        raise ValueError("Stored item coverage mismatch")
    days = Counter()
    nonpositive = 0
    for row in evidence["rows"]:
        stamp = row["source_bucket_utc"]
        if not stamp.endswith("T00:00:00+00:00"):
            raise ValueError("Non-daily timestamp")
        day = stamp[:10]
        values = stored[row["market_hash_name"]].get(day)
        if values != [row["history_price_usd"], row["volume"], row["volume_24h"]]:
            raise ValueError("Stored daily values differ from source")
        days[day] += 1
        nonpositive += Decimal(row["history_price_usd"]) <= 0
    if sum(map(len, stored.values())) != sum(days.values()):
        raise ValueError("Unexpected additional daily values")
    return days, nonpositive


def audit(db, label):
    db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    db.execute("SET LOCAL statement_timeout='60s'")
    db.execute("SET LOCAL lock_timeout='3s'")
    run = db.execute("""SELECT id,first_day,last_day,expected,completed_at
        FROM provider.run WHERE label=%s""", (label,)).fetchone()
    if not run or not run[-1]:
        raise ValueError("Revision not complete")
    rid, first, last, expected, _ = run
    dates = [(first + timedelta(days=i)).isoformat() for i in range((last-first).days + 1)]
    # Compare the frozen plan with the catalog at audit time without treating
    # subsequently added variants as omissions from the original snapshot.
    catalog = {r[0] for r in db.execute("SELECT market_hash_name FROM core.dim_item")}
    plans = db.execute("""SELECT ordinal,request FROM provider.batch
        WHERE run_id=%s ORDER BY ordinal""", (rid,)).fetchall()
    names = [n for _, req in plans if req["marketplace"] == MARKETS[0] for n in req["items"]]
    canonical = [req for market in sorted(MARKETS) for req in
                 plan_history(names, market, "daily", dates[0], dates[-1])]
    if len(plans) != expected or plans != list(enumerate(canonical)):
        raise ValueError("Unexpected batch order, item set or date scope")
    results = {}
    with db.cursor(name="raw_snapshot") as raw, db.cursor(name="saved_series") as saved:
        raw.itersize = 2
        saved.itersize = 500
        raw.execute("""SELECT ordinal,wire,request_id,wire_sha256,points,empty_count
            FROM provider.batch WHERE run_id=%s AND received_at IS NOT NULL
            ORDER BY ordinal""", (rid,))
        saved.execute("""SELECT ordinal,market_code,market_hash_name,samples
            FROM provider.series WHERE run_id=%s ORDER BY ordinal""", (rid,))
        batches, series = iter(raw), iter(saved)
        for ordinal, req in plans:
            batch = next(batches, None)
            if not batch or batch[0] != ordinal:
                raise ValueError(f"Missing checkpoint {ordinal}")
            market = req["marketplace"]
            rows = {}
            for _ in req["items"]:
                entry = next(series, None)
                if not entry or entry[:2] != (ordinal, market):
                    raise ValueError(f"Series scope mismatch at {ordinal}")
                rows[entry[2]] = entry[3]
            counts, nonpositive = reconcile_batch(req, bytes(batch[1]), batch[2:], rows)
            stats = results.setdefault(market, dict(batches=0, series=0, points=0,
                empty=0, full=0, nonpositive=0, wire_bytes=0, by_date=Counter(dict.fromkeys(dates, 0))))
            stats["batches"] += 1
            stats["series"] += len(rows)
            stats["points"] += sum(counts.values())
            stats["empty"] += batch[5]
            stats["full"] += sum(len(s) == len(dates) for s in rows.values())
            stats["nonpositive"] += nonpositive
            stats["wire_bytes"] += len(batch[1])
            stats["by_date"].update(counts)
            if (ordinal + 1) % 95 == 0:
                print("Verified batches", ordinal + 1, flush=True)
        if next(series, None) or next(batches, None):
            raise ValueError("Extra rows outside plan")
    for stats in results.values():
        counts = stats.pop("by_date")
        stats["dates_present"] = sum(bool(n) for n in counts.values())
        stats["min_daily_items"] = min(counts.values())
        stats["max_daily_items"] = max(counts.values())
    return dict(label=label, first=dates[0], last=dates[-1], batches=expected,
                items=len(names), catalog_added=len(catalog-set(names)),
                catalog_removed=len(set(names)-catalog), markets=results)


if __name__ == "__main__":
    import psycopg
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("label")
    args = parser.parse_args()
    with psycopg.connect(dbname=os.getenv("PGDATABASE", "cs2")) as connection:
        print(json.dumps(audit(connection, args.label), sort_keys=True))
