"""Fetch the two independent OpenSkin daily sources for one closed UTC target."""
import argparse
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
import shutil
import time

from src.hourly_sample import daily_rollup
from src.openskin_bulk import MARKETS
from src.openskin_history import plan_history, request_id
from src.openskin_raw import HTTPError
from src.provider import download, series


DAY = timedelta(days=1)
KINDS = ("hourly", "daily")


def fetch_start(target, previous, today):
    """Cover two prior days plus any missed dates inside the displayed month."""
    if type(target) is not date or target >= today:
        raise ValueError("Only a completed UTC date can be published")
    if previous and target <= previous:
        return None
    earliest = target - 29 * DAY
    return max(earliest, min(target - 2 * DAY, previous + DAY if previous else earliest))


def requests_for(names, first, target):
    if not names or len(set(names)) != len(names):
        raise ValueError("Expected a nonempty frozen catalog with unique variants")
    for page, offset in enumerate(range(0, len(names), 500)):
        for market in MARKETS:
            for kind in KINDS:
                req, = plan_history(names[offset:offset + 500], market, kind,
                                    first.isoformat(), target.isoformat())
                yield page, req


def encode(payload):
    return json.dumps(payload, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), allow_nan=False)


def summarize(req, body):
    if req["interval"] == "hourly":
        result = daily_rollup(req, body)
        payload = result["days"]
    elif req["interval"] == "daily":
        result, payload = series(req, body)
    else:
        raise ValueError("Unexpected interval")
    text = encode(payload)
    return (result["request_id"], result["wire_sha256"],
            hashlib.sha256(text.encode("utf-8")).hexdigest(), text)


def _plan(db, target, today):
    with db.transaction():
        previous = db.execute("""SELECT coalesce(
            (SELECT max(target) FROM provider.roll_run WHERE completed_at IS NOT NULL),
            (SELECT max(last_day) FROM provider.candle_run WHERE completed_at IS NOT NULL))""").fetchone()[0]
        first = fetch_start(target, previous, today)
        if first is None:
            return None
        row = db.execute("""SELECT id,first_fetch,names FROM provider.roll_run
                           WHERE target=%s""", (target,)).fetchone()
        if row:
            return row
        names = [row[0] for row in db.execute(
            'SELECT market_hash_name FROM core.dim_item ORDER BY market_hash_name COLLATE "C"')]
        if not names:
            raise ValueError("Empty catalog")
        rid = db.execute("""INSERT INTO provider.roll_run(target,first_fetch,names)
                            VALUES (%s,%s,%s) RETURNING id""", (target, first, names)).fetchone()[0]
        return rid, first, names


def collect(db, run, first, target, names, *, transport=download, sleep=time.sleep):
    """Each successful response commits independently, never storing hourly bodies."""
    saved = {(page, market, kind): identity for page, market, kind, identity in db.execute(
        "SELECT page,market_code,kind,request_id FROM provider.roll_batch WHERE run_id=%s", (run,))}
    reused, fetched = 0, 0
    for page, req in requests_for(names, first, target):
        key = (page, req["marketplace"], req["interval"])
        if key in saved:
            if saved[key] != request_id(req):
                raise ValueError("Frozen request differs from checkpoint")
            reused += 1
            continue
        if db.execute("SELECT 1 FROM provider.pause").fetchone():
            raise RuntimeError("Provider paused after HTTP 429, operator review required")
        if shutil.disk_usage("/").free < 15 * 1024**3:
            raise RuntimeError("Insufficient disk headroom for daily update")
        sleep(2)
        try:
            body = transport(req)
        except HTTPError as exc:
            if exc.status == 429:
                db.execute("""INSERT INTO provider.pause(singleton,paused_at,retry_after)
                    VALUES(true,clock_timestamp(),%s) ON CONFLICT DO NOTHING""", (exc.retry_after,))
            raise
        received = datetime.now(timezone.utc)
        identity, digest, daily_hash, text = summarize(req, body)
        del body
        db.execute("""INSERT INTO provider.roll_batch
               (run_id,page,market_code,kind,request_id,wire_sha256,received_at,daily_sha256,payload)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)""",
                   (run, *key, identity, digest, received, daily_hash, text))
        fetched += 1
        if fetched % 50 == 0:
            print("Validated daily requests", fetched, "resumed", reused, flush=True)
    if reused != len(saved):
        raise ValueError("Unplanned checkpoint")
    return fetched, reused


def run_daily(db, target):
    from src.publish_rolling import publish

    if not db.autocommit:
        raise ValueError("Checkpoints require autocommit")
    # The manual provider loader holds this same lock. The hourly ETL is independent.
    if not db.execute("SELECT pg_try_advisory_lock(20261227,2)").fetchone()[0]:
        raise RuntimeError("Another history import is running")
    try:
        plan = _plan(db, target, datetime.now(timezone.utc).date())
        if not plan:
            print("Already covered through", target)
            return
        rid, first, names = plan
        print("Rolling UTC history", first, target, "items", len(names), flush=True)
        fetched, reused = collect(db, rid, first, target, names)
        print("Daily summaries ready", fetched, "reused", reused, flush=True)
        publish(db, rid)
        print("Published both sources through", target, "revision", rid, flush=True)
    finally:
        db.execute("SELECT pg_advisory_unlock(20261227,2)")


def main():
    import psycopg
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    with psycopg.connect(dbname=os.getenv("PGDATABASE", "cs2"), host="/var/run/postgresql",
                         user="cs2_loader", autocommit=True) as db:
        run_daily(db, args.target)


if __name__ == "__main__":
    main()
