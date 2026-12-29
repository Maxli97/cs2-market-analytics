"""Run with python -m test.host_corrections on an isolated PostgreSQL host only.

All observations are synthetic. A forced rollback discards every inserted row.
PostgreSQL identity sequences in the acceptance database may advance.
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import gzip
import json
import os
import re
from uuid import uuid4

from src.collect_openskin import digest
from src.load_openskin import COLUMNS, copy_values, load_stage
from src.openskin_bulk import validate_bulk
from src.retention import audit
from src.sync_bronze import PREFIX, restore_stage
from test.test_sync_bronze import FakeS3


START = datetime(2018, 1, 1, tzinfo=timezone.utc)
SLOTS = [(START + timedelta(hours=i)).strftime("%Y%m%dT%H0000Z") for i in range(25)]
BUCKET = "synthetic-correction-test"


def check(condition, description):
    if not condition:
        raise AssertionError(description)


def fixtures(item):
    s3 = FakeS3(SLOTS)
    for i, slot in enumerate(SLOTS):
        base = f"{PREFIX}{slot}/"
        manifest = json.loads(s3.objects[base + "manifest.json"])
        quote = {"currency": "USD", "updated_at": START.isoformat()}
        if i not in (4, 24):
            quote["ask"] = {0: 10, 1: 14, 2: 0, 3: -1, 5: None}.get(i, 20)
        payload = {"count": 1, "updated_at": manifest["observed_at"], "data": {item: {"steam": quote}}}
        raw = gzip.compress(json.dumps(payload).encode(), mtime=0)
        manifest.update(wire_sha256=digest(raw), stored_sha256=digest(raw),
                        wire_bytes=len(raw), stored_bytes=len(raw), validation=validate_bulk(payload))
        s3.objects[base + "prices.json.gz"] = raw
        s3.objects[base + "manifest.json"] = json.dumps(manifest).encode()
    return s3


def load(db, s3, hour, *, skipped=False):
    with restore_stage(s3, BUCKET, SLOTS[hour]) as (stage, _):
        result = load_stage(stage, db)
    check(result["skipped"] is skipped and result["rows"] == 5, "Unexpected loader result")
    if not skipped:
        # The loader's ON COMMIT DROP runs only at the outermost transaction.
        db.execute("DROP TABLE pg_temp.incoming, pg_temp.current_batch")


def daily(db, item):
    return db.execute("""SELECT price_date,observed_sample_count,valid_sample_count,
        missing_sample_count,invalid_sample_count,ask_sum,mean_observed_ask,
        min_observed_ask,max_observed_ask,first_observed_ask,last_observed_ask
        FROM marts.agg_price_daily JOIN core.dim_item USING(item_id)
        JOIN core.dim_market USING(market_id)
        WHERE market_hash_name=%s AND market_code='steam' ORDER BY price_date""", (item,)).fetchall()


def latest(db, item):
    return db.execute("""SELECT l.observed_at,h.source_updated_at,h.ask,h.ask_state
        FROM core.price_latest l JOIN core.fact_price_history h USING(batch_key,item_id,market_id)
        JOIN core.dim_item USING(item_id) JOIN core.dim_market USING(market_id)
        WHERE market_hash_name=%s AND market_code='steam'""", (item,)).fetchone()


def check_unused(db, item):
    occupied = db.execute("""SELECT EXISTS(SELECT 1 FROM core.dim_item WHERE market_hash_name=%s)
        OR EXISTS(SELECT 1 FROM ops.ingestion_batch WHERE collection_hour=ANY(%s)
                  OR (observed_at>=%s AND observed_at<%s))""",
        (item, SLOTS, START, START + timedelta(hours=25))).fetchone()[0]
    check(not occupied, "Synthetic test scope is occupied")


def exercise(db, item):
    db.execute("SET LOCAL lock_timeout='5s'")
    db.execute("SELECT pg_advisory_xact_lock(20261227,1)")
    check_unused(db, item)
    s3 = fixtures(item)
    load(db, s3, 0)
    load(db, s3, 1)
    check(latest(db, item) == (START + timedelta(hours=1), START, 14, "positive"),
          "Same-source-time correction was lost")
    load(db, s3, 1, skipped=True)
    before = daily(db, item)
    with restore_stage(s3, BUCKET, SLOTS[1]) as (stage, manifest):
        # Same logical identity, different normalized data with a valid file digest.
        staged = stage / "quotes.jsonl"
        rows = [json.loads(line) for line in staged.read_bytes().splitlines()]
        next(r for r in rows if r["market_code"] == "steam")["ask"] = "99"
        data = b"".join(json.dumps(row).encode() + b"\n" for row in rows)
        staged.write_bytes(data)
        manifest.update(rows_bytes=len(data), rows_sha256=digest(data))
        (stage / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        try:
            load_stage(stage, db)
        except ValueError as exc:
            check("conflicts with existing" in str(exc), "Unexpected conflict reason")
        else:
            raise AssertionError("Conflicting replay was accepted")
    check(daily(db, item) == before, "Rejected replay changed aggregates")
    load(db, s3, 24)
    for hour in reversed(range(2, 24)):
        load(db, s3, hour)
    missing = (START + timedelta(days=1), START, None, "missing")
    check(latest(db, item) == missing, "Late data displaced the latest missing ask")
    totals = daily(db, item)
    check(totals == [(START.date(), 24, 20, 2, 2, 384, Decimal("19.2"), 10, 20, 10, 20),
                     (date(2018, 1, 2), 1, 0, 1, 0, 0, None, None, None, None, None)],
          "Daily counts, ordered samples or exact amounts differ")

    # Only this synthetic 24-hour day can qualify. Simulate the publication mark.
    changed = db.execute("""UPDATE ops.ingestion_batch SET tested_at=now()
        WHERE collection_hour=ANY(%s) AND raw_location LIKE %s AND status='published'""",
        (SLOTS, f"s3://{BUCKET}/%")).rowcount
    check(changed == 25, "Expected 25 synthetic publications")
    result = audit(db, s3, BUCKET, START.date(), apply=True)
    check(result["removed"] == 120 and result["pinned"] == 0, "Synthetic compaction mismatch")
    restored = []
    for hour in range(24):
        with restore_stage(s3, BUCKET, SLOTS[hour]) as (stage, manifest):
            with (stage / "quotes.jsonl").open("rb") as stream:
                restored.extend(copy_values(json.loads(line), manifest) for line in stream)
            check(load_stage(stage, db)["skipped"], "Compacted replay double-counted a batch")
    ask, state = COLUMNS.index("ask"), COLUMNS.index("ask_state")
    check(len(restored) == 120 and sum(row[ask] for row in restored if row[state] == "positive") == 384,
          "Reconstructed values did not match the retained day")
    check(daily(db, item) == totals and latest(db, item) == missing, "Replay changed retained evidence")


def main():
    target = os.environ.get("PGDATABASE", "")
    if not re.fullmatch(r"cs2_accept_[a-z0-9_]+", target):
        raise RuntimeError("Set PGDATABASE to an isolated acceptance database")
    import psycopg
    item = "Synthetic correction " + uuid4().hex
    with psycopg.connect(dbname=target, host="/var/run/postgresql", user="cs2_loader", autocommit=True) as db:
        check(db.execute("SELECT current_database(), current_user").fetchone() == (target, "cs2_loader"),
              "Wrong database or role")
        with db.transaction(force_rollback=True):
            exercise(db, item)
        check_unused(db, item)
    print("PASS 25 synthetic hours, same-time correction, UTC late data, missing latest, "
          "conflict rejection, 120 reconstructed rows, replay and rollback")


if __name__ == "__main__":
    main()
