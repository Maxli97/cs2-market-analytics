"""One complete UTC day at a time. Default to audit. Never schedule deletion implicitly."""
import argparse
from datetime import date, datetime, timedelta, timezone
import json
import os

from src.aws_collect import SOURCE_URL
from src.load_openskin import WAREHOUSE
from src.openskin_bulk import utc_timestamp
from src.sync_bronze import restore_stage

LEDGER = """SELECT batch_key,collection_hour,batch_id,raw_location,raw_sha256,rows_sha256,
 row_count,observed_at,source_url,source_mode,bronze_schema_version,transform_version,status,tested_at
 FROM ops.ingestion_batch WHERE observed_at >= %s AND observed_at < %s ORDER BY collection_hour"""
UNPINNED = """ FROM core.fact_price_history h WHERE h.batch_key=ANY(%s)
 AND NOT EXISTS (SELECT 1 FROM core.price_latest l
 WHERE (l.batch_key,l.item_id,l.market_id)=(h.batch_key,h.item_id,h.market_id))"""


def eligible(day, now):
    if now.tzinfo is None:
        raise ValueError("Expected timezone-aware maintenance time")
    return day < now.astimezone(timezone.utc).date() - timedelta(days=30)


def ledger(db, day):
    start = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    records = db.execute(LEDGER, (start, start + timedelta(days=1))).fetchall()
    expected = [(start + timedelta(hours=i)).strftime("%Y%m%dT%H0000Z") for i in range(24)]
    if [r[1] for r in records] != expected:
        raise ValueError("Expected 24 unique live slots on the receipt day")
    for row in records:
        if row[8:11] != (SOURCE_URL, "live", 2) or row[12] != "published" or not row[13]:
            raise ValueError("Incomplete publication evidence")
    return records


def audit(db, s3, bucket, day, apply=False):
    if not db.autocommit:
        raise ValueError("Use an idle autocommit connection")
    records = ledger(db, day)
    # The expensive S3 read must not hold the hourly writer lock.
    for row in records:
        with restore_stage(s3, bucket, row[1]) as (_, manifest):
            fields = ("batch_id", "raw_location", "raw_sha256", "rows_sha256", "row_count")
            if (tuple(manifest[k] for k in fields) != row[2:7]
                    or utc_timestamp(manifest["observed_at"]) != row[7]
                    or manifest["transform_version"] != row[11]):
                raise ValueError("Restored staging differs from published evidence")
    with db.transaction():
        db.execute("SET LOCAL lock_timeout='15s'")
        db.execute("SET LOCAL statement_timeout='5min'")
        db.execute("SELECT pg_advisory_xact_lock(20261227,1)")
        if ledger(db, day) != records:
            raise ValueError("Ledger changed during audit")
        keys = [row[0] for row in records]
        counts = dict(db.execute("""SELECT batch_key,count(*) FROM core.fact_price_history
            WHERE batch_key=ANY(%s) GROUP BY batch_key""", (keys,)).fetchall())
        if counts != {row[0]: row[6] for row in records}:
            raise ValueError("History counts differ or day already compacted")
        query = (WAREHOUSE / "reconcile_day.sql").read_text(encoding="utf-8")
        groups, samples, differences = db.execute(query, (keys, day)).fetchone()
        if differences or samples != sum(counts.values()):
            raise ValueError("Daily aggregate reconciliation failed")
        candidates = db.execute("SELECT count(*)" + UNPINNED, (keys,)).fetchone()[0]
        old = eligible(day, db.execute("SELECT now()").fetchone()[0])
        if apply:
            if not old:
                raise ValueError("Inside the protected retention period")
            removed = db.execute("DELETE" + UNPINNED, (keys,)).rowcount
            if removed != candidates:
                raise ValueError("Candidate count changed")
        return dict(day=str(day), eligible=old, groups=groups, samples=int(samples),
                    pinned=int(samples)-candidates, removed=candidates if apply else 0)


def main():
    import boto3
    import psycopg
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("day", type=date.fromisoformat)
    parser.add_argument("--apply-reviewed-day", type=date.fromisoformat,
                        help="Repeat the date only after approval and correction review")
    args = parser.parse_args()
    if args.apply_reviewed_day and args.apply_reviewed_day != args.day:
        parser.error("Reviewed day must match audited day")
    with psycopg.connect(dbname=os.environ.get("PGDATABASE", "cs2"), autocommit=True) as db:
        print(json.dumps(audit(db, boto3.client("s3"), os.environ["BRONZE_BUCKET"],
                               args.day, bool(args.apply_reviewed_day))))


if __name__ == "__main__":
    main()
