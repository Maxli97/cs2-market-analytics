"""Reconcile the complete daily archive against the frozen plan before publication."""
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal, localcontext
import re

from src.annual_history import (DAY, FIRST, HISTORY_END, ITEMS, LAST, MAX_ARCHIVE,
                                archive_size, counts, digest, encode, plan, request_id, signature)
from src.audit_hourly_daily import _day
from src.openskin_bulk import MARKETS


def dates(first, last):
    return {(first + i*DAY).isoformat() for i in range((last-first).days + 1)}


class Coverage:
    def __init__(self):
        self.dates = Counter()
        self.valid_days = Counter()
        self.items = set()
        self.slices = self.hours = self.valid_hours = self.complete_hours = self.single_hours = 0

    def add(self, name, kind, series, allowed):
        if not isinstance(series, dict) or not series.keys() <= allowed:
            raise ValueError("Date outside the exact request")
        self.slices += 1
        with localcontext() as ctx:
            for day, sample in series.items():
                if kind == "hourly":
                    hours, valid = _day(sample, ctx)
                    self.hours += hours
                    self.valid_hours += valid
                    self.complete_hours += valid == 24
                    self.single_hours += valid == 1
                else:
                    if (not isinstance(sample, list) or len(sample) != 3 or type(sample[0]) is not str
                            or any(x is not None and (type(x) is not int or x < 0) for x in sample[1:])):
                        raise ValueError("Invalid native evidence")
                    price = Decimal(sample[0])
                    if not price.is_finite():
                        raise ValueError("Nonfinite native price")
                    valid = price > 0
                self.dates[day] += 1
                if valid:
                    self.items.add(name)
                    self.valid_days[day] += 1

    def result(self):
        if max(self.dates.values(), default=0) > ITEMS:
            raise ValueError("Overlapping dates")
        return dict(items_with_positive=len(self.items), reported=sum(self.dates.values()),
                    positive=sum(self.valid_days.values()), distinct_dates=len(self.dates),
                    first=min(self.dates, default=None), last=max(self.dates, default=None),
                    hours=self.hours, valid_hours=self.valid_hours,
                    full_days=self.complete_hours, one_hour_days=self.single_hours,
                    by_day=dict(self.dates), valid_by_day=dict(self.valid_days))


def verify(db, rid):
    """Re-read every stored daily slice. Re-running a completed audit writes nothing."""
    with db.transaction():
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        db.execute("SET LOCAL statement_timeout='150s'")
        db.execute("SET LOCAL lock_timeout='3s'")
        names, planned, fingerprint, seed_id, completed = db.execute("""SELECT names,planned,
            plan_sha256,seed_id,finished_at FROM provider.annual_run
            WHERE id=%s AND first_day=%s AND last_day=%s""", (rid, FIRST, LAST)).fetchone()
        if len(names) != ITEMS or signature(names) != (planned, fingerprint):
            raise ValueError("Annual plan or catalog mismatch")
        nameset = set(names)
        full = dates(FIRST, LAST)
        stats = {(m,k):Coverage() for m in MARKETS for k in ("hourly","daily")}
        end_dates = dates(HISTORY_END + DAY, LAST)
        # The saved seed has no dependence on the mutable 30-day view.
        receipts = set(db.execute("""SELECT run_id,page,market_code,kind FROM provider.roll_sources
                                     WHERE run_id <= %s""", (seed_id,)))
        with db.cursor(name="annual_tail") as cursor:
            cursor.itersize = 250
            cursor.execute("""SELECT market_hash_name,market_code,kind,samples,seed_run,seed_page,refs
                              FROM provider.annual_seed WHERE run_id=%s""", (rid,))
            for name, market, kind, samples, old_run, old_page, refs in cursor:
                if name not in nameset or not refs.keys() <= samples.keys():
                    raise ValueError("Invalid seed name or provenance")
                for day in samples:
                    run, page = refs.get(day, [old_run, old_page])
                    if (run,page,market,kind) not in receipts:
                        raise ValueError("Missing seed receipt")
                stats[market,kind].add(name, kind, samples, end_dates)
        if any(group.slices != ITEMS for group in stats.values()):
            raise ValueError("Incomplete seed market")
        print("Verified paired seed", seed_id, flush=True)

        batches = db.execute("""SELECT ordinal,market_code,kind,first_day,last_day,
                request_id,wire_sha256,received_at,daily_sha256,wire_bytes,items,n_days,n_valid,n_hours
                FROM provider.annual_batch WHERE run_id=%s ORDER BY ordinal""", (rid,)).fetchall()
        if len(batches) != planned:
            raise ValueError("Missing annual batches")
        now = datetime.now(timezone.utc)
        slots, requested = Counter(), 0
        with db.cursor(name="annual_rows") as cursor:
            cursor.itersize = 250
            cursor.execute("""SELECT ordinal,market_hash_name,samples FROM provider.annual_series
                             WHERE run_id=%s ORDER BY ordinal,market_hash_name""", (rid,))
            rows = iter(cursor)
            for i, req in enumerate(plan(names)):
                idx,m,k,first,last,identity,wire,received,checksum,size,n,*nums = batches[i]
                if (i != idx or m != req["marketplace"] or k != req["interval"]
                        or req["from"] != first.isoformat() or req["to"] != last.isoformat()
                        or identity != request_id(req) or n != len(req["items"])
                        or not re.fullmatch("[0-9a-f]{64}",wire) or not 0 < size <= 8*1024**2
                        or not last < received.date() or received > now):
                    raise ValueError(f"Invalid checkpoint {i}")
                allowed = dates(first,last)
                if not allowed <= full:
                    raise ValueError("Date outside frozen year")
                payload = {}
                for _ in range(n):
                    entry = next(rows, None)
                    if not entry or entry[0] != i:
                        raise ValueError(f"Missing daily series in batch {i}")
                    _, name, samples = entry
                    payload[name] = samples
                    stats[m,k].add(name, k, samples, allowed)
                if (set(payload) != set(req["items"]) or digest(encode(payload).encode()) != checksum
                        or counts(payload,k) != tuple(nums)):
                    raise ValueError(f"Invalid payload {i}")
                slots[m,k] += n * len(allowed)
                requested += n
                if (i+1) % 100 == 0:
                    print("Audited", i+1, "of", planned, flush=True)
            if next(rows, None) is not None:
                raise ValueError("Unexpected annual rows")
        if any(slots[key] + ITEMS*len(end_dates) != ITEMS*365 for key in stats):
            raise ValueError("Incomplete year plan")
        groups = {m:{k:stats[m,k].result() for k in ("hourly","daily")} for m in MARKETS}
        totals = {"batches":planned, "items":len(names), "days":len(full), "slices":requested,
                  "wire_bytes":sum(row[9] for row in batches), "relation_bytes":archive_size(db)}
        for k in ("hourly","daily"):
            totals[k] = {key:sum(groups[m][k][key] for m in MARKETS)
                         for key in ("reported","positive","hours","valid_hours","full_days","one_hour_days")}
        if totals["relation_bytes"] > MAX_ARCHIVE or not all(g.valid_days for g in stats.values()):
            raise ValueError("Budget or annual coverage check failed")
        result = {"totals":totals, "markets":groups}
        if not completed:
            db.execute("""UPDATE provider.annual_run SET finished_at=clock_timestamp(),audit=%s::jsonb
                          WHERE id=%s AND finished_at IS NULL""", (encode(result),rid))
        return result
