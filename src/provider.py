"""Append-only, resumable provider daily snapshots. Run as the loader."""
import argparse
from datetime import date, datetime, timezone
import http.client
import json
import os
import shutil
import time

from src.openskin_bulk import MARKETS
from src.openskin_history import plan_history, validate_history, request_id
from src.openskin_raw import HTTPError

URL = "https://api.openskin.dev/v1/history/batch"
MAX_BODY = 8 * 1024**2


def fetch(request):
    conn = http.client.HTTPSConnection("api.openskin.dev", timeout=45)
    try:
        conn.request("POST", "/v1/history/batch", json.dumps(request).encode(),
                     {"Content-Type": "application/json", "Accept-Encoding": "gzip",
                      "User-Agent": "Mozilla/5.0"})
        response = conn.getresponse()
        if response.status != 200:
            raise HTTPError(response.status, URL, response.getheader("Retry-After"))
        wire = response.read(MAX_BODY + 1)
        length = response.getheader("Content-Length")
        if len(wire) > MAX_BODY or (length is not None and int(length) != len(wire)):
            raise ValueError("Invalid wire size")
        return wire
    finally:
        conn.close()


def download(request, transport=fetch, sleep=time.sleep):
    for attempt in range(3):
        try:
            return transport(request)
        except HTTPError as exc:
            if exc.status not in (500, 502, 503, 504) or exc.retry_after or attempt == 2:
                raise
        except (TimeoutError, ConnectionError, http.client.IncompleteRead):
            if attempt == 2:
                raise
        sleep(5 * (2 ** attempt))


def series(request, wire):
    result = validate_history(request, wire)
    grouped = {name: {} for name in request["items"]}
    for row in result["rows"]:
        timestamp = row["source_bucket_utc"]
        if not timestamp.endswith("T00:00:00+00:00") or request["interval"] != "daily":
            raise ValueError("Expected UTC daily bucket")
        grouped[row["market_hash_name"]][timestamp[:10]] = [
            row["history_price_usd"], row["volume"], row["volume_24h"]]
    return result, grouped


def create_plan(db, label, first, last):
    if not 0 <= (last - first).days < 30 or last >= datetime.now(timezone.utc).date():
        raise ValueError("Expected up to 30 completed UTC dates")
    with db.transaction():
        row = db.execute("SELECT id,first_day,last_day FROM provider.run WHERE label=%s", (label,)).fetchone()
        if row:
            if row[1:] != (first, last):
                raise ValueError("Use a new revision label for different dates")
            return row[0]
        names = [r[0] for r in db.execute("SELECT market_hash_name FROM core.dim_item")]
        plans = [p for m in sorted(MARKETS) for p in plan_history(
            names, m, "daily", first.isoformat(), last.isoformat())]
        run = db.execute("""INSERT INTO provider.run(label,first_day,last_day,expected)
            VALUES(%s,%s,%s,%s) RETURNING id""", (label, first, last, len(plans))).fetchone()[0]
        with db.cursor().copy("COPY provider.batch(run_id,ordinal,request,request_id) FROM STDIN") as cp:
            for i, body in enumerate(plans):
                cp.write_row((run, i, json.dumps(body), request_id(body)))
        return run


def save(db, run, ordinal, request, wire, received):
    result, grouped = series(request, wire)
    with db.transaction():
        updated = db.execute("""UPDATE provider.batch SET received_at=%s,wire=%s,
          wire_sha256=%s,points=%s,empty_count=%s WHERE run_id=%s AND ordinal=%s
          AND request_id=%s AND received_at IS NULL""",
          (received, wire, result["wire_sha256"], len(result["rows"]),
           len(result["empty_items"]), run, ordinal, result["request_id"]))
        if updated.rowcount != 1:
            raise ValueError("Checkpoint conflict")
        with db.cursor().copy("COPY provider.series FROM STDIN") as cp:
            for name, samples in grouped.items():
                cp.write_row((run, ordinal, name, request["marketplace"], json.dumps(samples)))


def run_batches(db, args):
    if not db.execute("SELECT pg_try_advisory_lock(20261227,2)").fetchone()[0]:
        raise RuntimeError("History worker already active")
    run = create_plan(db, args.label, args.first, args.last)
    pending = db.execute("""SELECT ordinal,request FROM provider.batch WHERE run_id=%s
        AND received_at IS NULL ORDER BY ordinal LIMIT %s""", (run, args.limit)).fetchall()
    for ordinal, request in pending:
        if db.execute("SELECT 1 FROM provider.pause").fetchone():
            raise RuntimeError("Provider paused after 429. Review before resuming.")
        if shutil.disk_usage("/").free < 15 * 1024**3:
            raise RuntimeError("Insufficient disk headroom")
        time.sleep(2)
        try:
            wire = download(request)
        except HTTPError as exc:
            if exc.status == 429:
                db.execute("INSERT INTO provider.pause VALUES(true,now(),%s) ON CONFLICT DO NOTHING",
                           (exc.retry_after,))
            raise
        save(db, run, ordinal, request, wire, datetime.now(timezone.utc))
        print("Saved", run, ordinal, request["marketplace"], len(wire), flush=True)
    with db.transaction():
        row = db.execute("""SELECT count(*),count(received_at),sum(points),sum(empty_count),
            sum(octet_length(wire)) FROM provider.batch WHERE run_id=%s""", (run,)).fetchone()
        if row[0] == row[1]:
            if not row[2]:
                raise ValueError("No points in provider snapshot")
            cursor = db.execute("""UPDATE provider.run SET completed_at=coalesce(completed_at,now())
                WHERE id=%s AND expected=%s AND NOT EXISTS (
                SELECT 1 FROM provider.batch b LEFT JOIN provider.series s USING(run_id,ordinal)
                WHERE b.run_id=%s GROUP BY b.run_id,b.ordinal
                HAVING count(s.market_hash_name)<>jsonb_array_length(b.request->'items'))""",
                (run, row[0], run))
            if not cursor.rowcount:
                raise ValueError("Incomplete snapshot")
        print("planned, saved, points, empty series, bytes", row)
    return row[0] - row[1]


def main():
    import psycopg
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("label")
    parser.add_argument("first", type=date.fromisoformat)
    parser.add_argument("last", type=date.fromisoformat)
    parser.add_argument("--limit", type=int, default=1, choices=range(1, 501), metavar="1..500")
    args = parser.parse_args()
    with psycopg.connect(dbname=os.getenv("PGDATABASE", "cs2"), autocommit=True) as db:
        if run_batches(db, args):
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
