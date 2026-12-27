"""Transactionally COPY one verified staging batch into PostgreSQL 16."""

import argparse
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from pathlib import Path

from src.openskin_bulk import MARKETS, utc_timestamp
from src.stage_openskin import verify_stage

WAREHOUSE = Path(__file__).resolve().parents[1] / "warehouse"
COLUMNS = ("market_hash_name", "market_code", "market_state", "ask", "bid", "currency",
           "ask_state", "bid_state", "native_ask", "native_bid", "native_currency",
           "native_ask_state", "native_bid_state", "source_updated_at", "source_updated_at_raw",
           "payload_updated_at_raw", "observation_provenance")
AMOUNTS = ("ask", "bid", "native_ask", "native_bid")
STATES = {"missing", "null", "zero", "negative", "positive"}


def copy_values(row, manifest):
    for field in ("batch_id", "raw_sha256", "transform_version", "observed_at", "collection_hour"):
        if row.get(field) != manifest.get(field):
            raise ValueError(f"Row lineage mismatch: {field}")
    if row.get("market_code") not in MARKETS or not isinstance(row.get("market_hash_name"), str) or not row["market_hash_name"].strip():
        raise ValueError("Invalid item/market key")
    if row.get("market_state") not in {"present", "missing", "null"}:
        raise ValueError("Invalid market state")
    converted = dict(row)
    for field in AMOUNTS:
        value, state = row.get(field), row.get(field + "_state")
        if state not in STATES or ((value is None) != (state in {"missing", "null"})):
            raise ValueError(f"Invalid {field} state/value")
        if value is not None:
            if not isinstance(value, str):
                raise ValueError("Amounts must be decimal strings")
            try:
                number = Decimal(value)
            except InvalidOperation as exc:
                raise ValueError("Invalid decimal") from exc
            if not number.is_finite() or state != ("positive" if number > 0 else "negative" if number < 0 else "zero"):
                raise ValueError("Decimal state mismatch")
            converted[field] = number
    if row.get("source_updated_at") is not None:
        converted["source_updated_at"] = utc_timestamp(row["source_updated_at"])
    for field in ("currency", "native_currency"):
        if row.get(field) is not None and (not isinstance(row[field], str) or not row[field].strip()):
            raise ValueError("Invalid currency")
    return tuple(converted.get(key) for key in COLUMNS)


def load_stage(stage, connection=None):
    stage = Path(stage)
    manifest = verify_stage(stage)
    if manifest.get("row_count", 0) <= 0 or manifest["row_count"] % len(MARKETS):
        raise ValueError("Expected five rows per item")
    if connection is None:
        import psycopg
        with psycopg.connect(dbname=os.environ.get("PGDATABASE", "cs2")) as conn:
            return load_stage(stage, conn)
    # One transaction and a global ingestion lock: retries/concurrent catch-up cannot double-add daily sums.
    with connection.transaction():
        with connection.cursor() as cur:
            cur.execute("SET LOCAL TIME ZONE 'UTC'")
            cur.execute("SET LOCAL statement_timeout='15min'")
            cur.execute("SET LOCAL lock_timeout='60s'")
            cur.execute("SELECT pg_advisory_xact_lock(20261227,1)")
            cur.execute("SELECT rows_sha256,status,raw_sha256,transform_version FROM ops.ingestion_batch WHERE batch_id=%s", (manifest["batch_id"],))
            existing = cur.fetchone()
            if existing:
                if existing != (manifest["rows_sha256"], "published", manifest["raw_sha256"], manifest["transform_version"]):
                    raise ValueError("Batch conflicts with existing database lineage/state")
                return {"batch_id": manifest["batch_id"], "rows": manifest["row_count"], "skipped": True}
            cur.execute("CREATE TEMP TABLE incoming (market_hash_name text COLLATE \"C\",market_code text,market_state text,ask numeric,bid numeric,currency text,ask_state text,bid_state text,native_ask numeric,native_bid numeric,native_currency text,native_ask_state text,native_bid_state text,source_updated_at timestamptz,source_updated_at_raw text,payload_updated_at_raw text,observation_provenance text,PRIMARY KEY(market_hash_name,market_code)) ON COMMIT DROP")
            checksum, count = hashlib.sha256(), 0
            with cur.copy("COPY incoming (" + ",".join(COLUMNS) + ") FROM STDIN") as copier:
                with (stage / "quotes.jsonl").open("rb") as stream:
                    for line in stream:
                        checksum.update(line)
                        copier.write_row(copy_values(json.loads(line), manifest))
                        count += 1
            if count != manifest["row_count"] or checksum.hexdigest() != manifest["rows_sha256"]:
                raise ValueError("Staging changed during COPY")
            cur.execute("SELECT 1 FROM incoming GROUP BY market_hash_name HAVING count(*)<>5 LIMIT 1")
            if cur.fetchone():
                raise ValueError("Each item must have exactly five markets")
            cur.execute("""INSERT INTO ops.ingestion_batch(batch_id,rows_sha256,raw_sha256,source_url,source_mode,
 observed_at,collection_hour,bronze_schema_version,transform_version,raw_location,row_count,status)
 VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'validated') RETURNING batch_key""",
                        tuple(manifest.get(key) for key in ("batch_id", "rows_sha256", "raw_sha256", "source_url", "source_mode", "observed_at", "collection_hour", "bronze_schema_version", "transform_version", "raw_location", "row_count")))
            batch_key = cur.fetchone()[0]
            cur.execute("CREATE TEMP TABLE current_batch ON COMMIT DROP AS SELECT * FROM ops.ingestion_batch WHERE batch_key=%s", (batch_key,))
            cur.execute("ANALYZE incoming")
            cur.execute("ANALYZE current_batch")
            cur.execute((WAREHOUSE / "publish.sql").read_text(encoding="utf-8"))
            cur.execute("UPDATE ops.ingestion_batch SET status='published',published_at=now() WHERE batch_key=%s", (batch_key,))
    return {"batch_id": manifest["batch_id"], "rows": manifest["row_count"], "skipped": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = load_stage(args.stage)
    except (OSError, ValueError, RuntimeError, ImportError) as exc:
        parser.exit(1, f"Load failed: {exc}\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
