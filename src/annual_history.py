"""One authorized year of paired daily data on the existing daytime host."""
import argparse
from datetime import date, datetime, timedelta, timezone
import gzip
import hashlib
import http.client
import io
import json
import os
import shutil
import time

from src.hourly_sample import rollup_validated
from src.openskin_bulk import MARKETS
from src.openskin_history import plan_history, request_id, validate_history
from src.openskin_raw import HTTPError
from src.provider import fetch, series
from src.rolling_daily import encode


LABEL = "daily_20251230_20261229_v1"
FIRST = date(2025, 12, 30)
LAST = date(2026, 12, 29)
DAY = timedelta(days=1)
HISTORY_END = LAST - 30 * DAY
ITEMS = 47_004
GIB = 1024**3
MAX_ARCHIVE = 5 * GIB
MIN_FREE = 20 * GIB
MAX_ATTEMPTS = 11_400
MAX_DECODED = 75 * 1024**2
LOCAL = timezone(timedelta(hours=-7))


def digest(body):
    return hashlib.sha256(body).hexdigest()


def windows(market, kind):
    """Partition sparse early history and dense recent history without skipping dates."""
    if market not in MARKETS or kind not in ("hourly", "daily"):
        raise ValueError("Unknown daily source")
    if kind == "daily":
        ends = []
    elif market == "steam":
        ends = [date(2026, 5, 31), date(2026, 8, 31)]
    elif market == "skinport":
        ends = [date(2026, 6, 30)]
    else:
        ends = [date(2026, 7, 18), date(2026, 9, 1), date(2026, 10, 16)]
    start = FIRST
    for end in [*ends, HISTORY_END]:
        yield start, end
        start = end + DAY


def plan(names):
    if not names or len(set(names)) != len(names):
        raise ValueError("Expected a unique, frozen catalog")
    names = sorted(names, key=lambda n: digest(n.encode("utf-8")))
    for offset in range(0, len(names), 500):
        for market in MARKETS:
            for kind in ("daily", "hourly"):
                for first, last in windows(market, kind):
                    req, = plan_history(names[offset:offset + 500], market, kind,
                                        first.isoformat(), last.isoformat())
                    yield req


def signature(names):
    h = hashlib.sha256()
    count = 0
    for count, req in enumerate(plan(names), 1):
        h.update(request_id(req).encode("ascii"))
    return count, h.hexdigest()


def reduce_response(req, body):
    """Expand only bounded bodies, validating every requested name and UTC timestamp."""
    if body.startswith(b"\x1f\x8b"):
        with gzip.GzipFile(fileobj=io.BytesIO(body)) as stream:
            # Guard before JSON materialization, including unexpectedly dense old windows.
            size = 0
            while chunk := stream.read(1024**2):
                size += len(chunk)
                if size > MAX_DECODED:
                    raise ValueError("Response outside the approved working set")
    if req["interval"] == "hourly":
        return rollup_validated(req, validate_history(req, body))["days"]
    if req["interval"] == "daily":
        return series(req, body)[1]
    raise ValueError("Unsupported interval")


def counts(payload, kind):
    from decimal import Decimal
    n = valid = hours = 0
    for samples in payload.values():
        n += len(samples)
        if kind == "hourly":
            hours += sum(row["hours"] for row in samples.values())
            valid += sum(row["valid"] > 0 for row in samples.values())
        else:
            valid += sum(Decimal(row[0]) > 0 for row in samples.values())
    return n, valid, hours


def archive_size(db):
    return int(db.execute("""SELECT coalesce(sum(pg_total_relation_size(oid)),0)
        FROM pg_class WHERE relnamespace='provider'::regnamespace AND relkind='r'
          AND relname IN ('annual_run','annual_seed','annual_batch','annual_series')""").fetchone()[0])


def check_capacity(size, free, completed, total, attempts):
    if (free < MIN_FREE or size >= MAX_ARCHIVE or attempts >= MAX_ATTEMPTS
            or (completed >= 220 and max(0, size - 400 * 1024**2) * total / completed
                + 400 * 1024**2 > MAX_ARCHIVE)):
        raise RuntimeError("Capacity/budget guard. Stop for operator review.")


def seconds_left(now):
    """Run only 10:00–18:40 UTC−07, separate from the morning refresh."""
    current = now.astimezone(LOCAL)
    if current.hour < 10:
        return 0
    return max(0, int((current.replace(hour=18, minute=40, second=0, microsecond=0) - current).total_seconds()))


def initialize(db):
    with db.transaction():
        old = db.execute("""SELECT id,names,planned,plan_sha256,finished_at,attempts
                            FROM provider.annual_run WHERE label=%s FOR UPDATE""", (LABEL,)).fetchone()
        if old:
            if old[2:4] != signature(old[1]):
                raise ValueError("Frozen annual plan mismatch")
            return old
        seed = db.execute("""SELECT id,names FROM provider.roll_run
            WHERE target=%s AND completed_at IS NOT NULL""", (LAST,)).fetchone()
        if not seed or len(seed[1]) != ITEMS or len(set(seed[1])) != ITEMS:
            raise ValueError("Expected verified paired seed catalog")
        seed_id, names = seed
        total, fingerprint = signature(names)
        rid = db.execute("""INSERT INTO provider.annual_run
            (label,first_day,last_day,seed_id,names,planned,plan_sha256)
            VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (LABEL, FIRST, LAST, seed_id, names, total, fingerprint)).fetchone()[0]
        n = db.execute("""INSERT INTO provider.annual_seed
              (run_id,market_hash_name,market_code,kind,samples,seed_run,seed_page,refs)
            SELECT %s,market_hash_name,market_code,kind,samples,seed_run,seed_page,refs
            FROM provider.roll_series WHERE run_id=%s""", (rid, seed_id)).rowcount
        if n != 2 * ITEMS * len(MARKETS):
            raise ValueError("Paired seed is no longer current or incomplete")
        return rid, names, total, fingerprint, None, 0


def save(db, rid, ordinal, req, body, received):
    payload = reduce_response(req, body)
    group = req["interval"]
    checksum = digest(encode(payload).encode())
    n, valid, hours = counts(payload, group)
    with db.transaction():
        db.execute("""INSERT INTO provider.annual_batch
           (run_id,ordinal,market_code,kind,first_day,last_day,request_id,received_at,
            wire_sha256,daily_sha256,wire_bytes,items,n_days,n_valid,n_hours)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
           (rid, ordinal, req["marketplace"], group, date.fromisoformat(req["from"]),
            date.fromisoformat(req["to"]), request_id(req), received, digest(body),
            checksum, len(body), len(payload), n, valid, hours))
        with db.cursor().copy("""COPY provider.annual_series
                  (run_id,ordinal,market_hash_name,samples) FROM STDIN""") as cp:
            for name, daily in payload.items():
                cp.write_row((rid, ordinal, name, encode(daily)))
    return n


def get_body(db, rid, req, transport=fetch, sleep=time.sleep):
    """Count actual attempts. Persist HTTP 429 to the project-wide pause."""
    for attempt in range(3):
        if db.execute("SELECT 1 FROM provider.pause").fetchone():
            raise RuntimeError("OpenSkin history paused")
        if not db.execute("""UPDATE provider.annual_run SET attempts=attempts+1
                WHERE id=%s AND attempts<%s AND finished_at IS NULL RETURNING attempts""",
                (rid, MAX_ATTEMPTS)).fetchone():
            raise RuntimeError("Attempt allowance exhausted or already finished")
        try:
            return transport(req)
        except HTTPError as exc:
            if exc.status == 429:
                db.execute("""INSERT INTO provider.pause(singleton,paused_at,retry_after)
                    VALUES(true,clock_timestamp(),%s) ON CONFLICT DO NOTHING""", (exc.retry_after,))
            if exc.retry_after or exc.status not in (500, 502, 503, 504, 520, 522, 524, 525) or attempt == 2:
                raise
        except (TimeoutError, ConnectionError, http.client.IncompleteRead):
            if attempt == 2:
                raise
        sleep(8 * 2**attempt)


def work(db, *, seconds=1200, limit=None):
    """Return True only after the independent database audit and visibility gate."""
    if not db.autocommit:
        raise ValueError("Autocommit required for independent checkpoints")
    # A completed archive never needs a network slot, even if an operator
    # has already finished the audit while this sensor was rescheduled.
    status = db.execute("""SELECT finished_at,planned,
        (SELECT count(*) FROM provider.annual_batch b WHERE b.run_id=r.id)
        FROM provider.annual_run r WHERE label=%s""", (LABEL,)).fetchone()
    if status and status[0]:
        return True
    remaining = seconds_left(datetime.now(timezone.utc))
    ready = bool(status and status[1] == status[2])
    if not remaining or (remaining < 210 and not ready):
        return False
    if not db.execute("SELECT pg_try_advisory_lock(20261227,2)").fetchone()[0]:
        return False
    try:
        deadline = time.monotonic() + min(seconds, remaining - 190)
        check_capacity(archive_size(db), shutil.disk_usage("/").free, 0, 1, 0)
        rid, names, total, _, completed_at, attempts = initialize(db)
        if completed_at:
            return True
        prior = dict(db.execute("""SELECT ordinal,request_id FROM provider.annual_batch
                                   WHERE run_id=%s""", (rid,)))
        print("Annual progress", len(prior), total, "attempts", attempts, flush=True)
        saved, wait_until = 0, time.monotonic() + 2
        for ordinal, req in enumerate(plan(names)):
            if ordinal in prior:
                if request_id(req) != prior[ordinal]:
                    raise ValueError("Wrong checkpoint identity")
                continue
            if time.monotonic() >= deadline or (limit is not None and saved >= limit):
                return False
            if saved % 10 == 0:
                check_capacity(archive_size(db), shutil.disk_usage("/").free,
                               saved + len(prior), total, attempts + saved)
            time.sleep(max(0.0, wait_until - time.monotonic()))
            body = get_body(db, rid, req)
            received = datetime.now(timezone.utc)
            wait_until = time.monotonic() + 2
            save(db, rid, ordinal, req, body, received)
            del body
            saved += 1
            if saved % 10 == 0:
                print("Verified and saved", len(prior) + saved, "of", total, flush=True)
        # 18:40 is already twenty minutes before the host stops. At this
        # point there is no more HTTP traffic, only the atomic local audit.
        if not seconds_left(datetime.now(timezone.utc)):
            return False
        from src.audit_annual import verify
        result = verify(db, rid)
        print("Audited annual archive", encode(result["totals"]), flush=True)
        return True
    finally:
        db.execute("SELECT pg_advisory_unlock(20261227,2)")


def main():
    import psycopg
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, choices=range(1, 101), metavar="1..100")
    args = parser.parse_args()
    with psycopg.connect(dbname="cs2", user="cs2_loader", host="/var/run/postgresql", autocommit=True) as db:
        return 0 if work(db, limit=args.limit) else 2


if __name__ == "__main__":
    raise SystemExit(main())
