"""Run only in a new isolated acceptance DB with no ingestion records."""
from datetime import date
import os
import psycopg

from src.retention import audit
from src.sync_bronze import sync_bronze
from test.test_sync_bronze import FakeS3


def main():
    target = os.environ["PGDATABASE"]
    if not target.startswith("cs2_accept_"):
        raise RuntimeError("An isolated acceptance database is required")
    with psycopg.connect(dbname=target, autocommit=True) as db:
        if db.info.dbname != target or db.execute("SELECT 1 FROM ops.ingestion_batch").fetchone():
            raise RuntimeError("Expected empty isolated DB")
        s3 = FakeS3([f"20200101T{hour:02}0000Z" for hour in range(24)])
        result = sync_bronze(s3, db, "bucket")
        assert result["published"] == 24, result
        db.execute("UPDATE ops.ingestion_batch SET tested_at=now()")
        day = date(2020, 1, 1)
        plan = audit(db, s3, "bucket", day)
        assert plan["pinned"] == 5 and plan["samples"] == 120 and not plan["removed"]
        with db.transaction(force_rollback=True):
            db.execute("UPDATE marts.agg_price_daily SET ask_sum=100")
            try:
                audit(db, s3, "bucket", day, True)
            except ValueError as exc:
                assert "reconciliation" in str(exc)
            else:
                raise AssertionError("Corrupt aggregate accepted")
        with db.transaction(force_rollback=True):
            result = audit(db, s3, "bucket", day, True)
            assert result["removed"] == 115
            assert db.execute("SELECT count(*) FROM core.price_latest").fetchone()[0] == 5
            assert db.execute("SELECT sum(observed_sample_count) FROM marts.agg_price_daily").fetchone()[0] == 120
            assert sync_bronze(s3, db, "bucket")["skipped"] == 24
        assert db.execute("SELECT count(*) FROM core.fact_price_history").fetchone()[0] == 120
        print("Isolation, reconciliation, pins, rollback and replay passed")


if __name__ == "__main__":
    main()
