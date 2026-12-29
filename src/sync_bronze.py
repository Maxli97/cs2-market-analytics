"""Catch up published S3 Bronze snapshots into PostgreSQL without fetching prices."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import tempfile

from src.aws_collect import MAX_MANIFEST_BYTES, SOURCE_URL
from src.collect_openskin import verify_batch
from src.load_openskin import load_stage
from src.openskin_bulk import utc_timestamp
from src.openskin_raw import MAX_WIRE_BYTES, decode_json
from src.stage_openskin import source_identity, stage_batch

PREFIX = "openskin/prices/"
MANIFEST_KEY = re.compile(r"^openskin/prices/(\d{8}T\d{2}0000Z)/manifest\.json$")
HOUR = timedelta(hours=1)


def _hour(value):
    parsed = utc_timestamp(value) if isinstance(value, str) else value
    if not isinstance(parsed, datetime) or parsed.tzinfo is None:
        raise ValueError("Expected an explicit UTC hour")
    parsed = parsed.astimezone(timezone.utc)
    if parsed.minute or parsed.second or parsed.microsecond:
        raise ValueError("Range boundaries must fall on UTC hours")
    return parsed


def _slot(value):
    return value.strftime("%Y%m%dT%H0000Z")


def _slot_time(value):
    return datetime.strptime(value, "%Y%m%dT%H0000Z").replace(tzinfo=timezone.utc)


def _download(s3, bucket, key, maximum):
    response = s3.get_object(Bucket=bucket, Key=key)
    stream = response["Body"]
    try:
        body = stream.read(maximum + 1)
    finally:
        stream.close()
    if len(body) > maximum or response.get("ContentLength", len(body)) != len(body):
        raise ValueError("S3 object size mismatch or safety limit exceeded")
    return body


def _read_manifest(s3, bucket, key, hour):
    encoded = _download(s3, bucket, key, MAX_MANIFEST_BYTES)
    manifest = decode_json(encoded)
    if (not isinstance(manifest, dict) or manifest.get("schema_version") != 2
            or manifest.get("mode") != "live" or manifest.get("collection_hour") != hour
            or manifest.get("source_url") != SOURCE_URL):
        raise ValueError("S3 manifest source, schema or hourly identity mismatch")
    if _slot(utc_timestamp(manifest.get("collection_started_at"))) != hour:
        raise ValueError("S3 collection start differs from key hour")
    for field in ("stored_sha256", "wire_sha256"):
        if not isinstance(manifest.get(field), str) or not re.fullmatch(r"[0-9a-f]{64}", manifest[field]):
            raise ValueError("S3 manifest lacks valid raw lineage")
    return manifest, encoded


@contextmanager
def restore_stage(s3, bucket, hour):
    """Reconstruct an isolated stage without invoking the publication ledger."""
    manifest, encoded = _read_manifest(s3, bucket, f"{PREFIX}{hour}/manifest.json", hour)
    raw_key = f"{PREFIX}{hour}/prices.json.gz"
    raw = _download(s3, bucket, raw_key, MAX_WIRE_BYTES)
    with tempfile.TemporaryDirectory(prefix="openskin-sync-") as folder:
        batch = Path(folder) / "bronze"
        batch.mkdir()
        (batch / "manifest.json").write_bytes(encoded)
        (batch / "prices.json.gz").write_bytes(raw)
        verify_batch(batch, SOURCE_URL)
        stage, evidence, _ = stage_batch(batch, Path(folder) / "stage",
                                         live_hour=hour, source_url=SOURCE_URL)
        evidence["raw_location"] = f"s3://{bucket}/{raw_key}"
        (stage / "manifest.json").write_text(json.dumps(evidence), encoding="utf-8")
        yield stage, evidence


def _published(connection):
    with connection.cursor() as cursor:
        cursor.execute("""SELECT collection_hour,batch_id,raw_sha256,raw_location
 FROM ops.ingestion_batch WHERE status='published' AND source_url=%s
 AND source_mode='live' AND collection_hour IS NOT NULL""", (SOURCE_URL,))
        rows = cursor.fetchall()
    # End the read transaction before the loader's transaction-level ingestion lock.
    if not connection.autocommit:
        connection.commit()
    result = {}
    for hour, batch_id, raw_sha, location in rows:
        if hour in result:
            raise ValueError("Database contains duplicate published source hours")
        result[hour] = {"batch_id": batch_id, "raw_sha256": raw_sha, "raw_location": location}
    return result


def sync_bronze(s3, connection, bucket, *, start=None, end=None, max_batches=24):
    """Process oldest unpublished snapshots; end is exclusive, errors never fill gaps."""
    if not isinstance(bucket, str) or not bucket.strip():
        raise ValueError("BRONZE_BUCKET is required")
    if type(max_batches) is not int or not 1 <= max_batches <= 744:
        raise ValueError("max_batches must be between 1 and 744")
    explicit_range = start is not None or end is not None
    start, end = _hour(start) if start is not None else None, _hour(end) if end is not None else None
    if start is not None and end is not None and start >= end:
        raise ValueError("Range start must precede end")
    manifests = {}
    paginator = s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Prefix=PREFIX):
        for entry in page.get("Contents", []):
            key = entry["Key"]
            match = MANIFEST_KEY.fullmatch(key)
            if not match:
                if key.endswith("/manifest.json"):
                    raise ValueError("Unexpected Bronze manifest key")
                continue
            hour = match.group(1)
            when = _slot_time(hour)
            if (start is None or when >= start) and (end is None or when < end):
                manifests[hour] = key
    published = _published(connection)
    scoped = {hour: record for hour, record in published.items()
              if (start is None or _slot_time(hour) >= start) and (end is None or _slot_time(hour) < end)}
    summary = {"discovered": len(manifests), "published": 0, "skipped": 0,
               "remaining": 0, "missing_hours": [], "errors": []}
    if manifests:
        start = start or _slot_time(min(manifests))
        end = end or (_slot_time(max(manifests)) + HOUR)
    if start is not None and end is not None:
        if (end - start) / HOUR > 24 * 366 * 5:
            raise ValueError("Missing-hour report is limited to five years per run")
        when = start
        while when < end:
            hour = _slot(when)
            if hour not in manifests:
                summary["missing_hours"].append(hour)
            when += HOUR
    # Check the newest published manifest on routine runs; explicit ranges audit all.
    audit = sorted(scoped) if explicit_range else []
    if scoped and not audit:
        audit = [max(scoped)]
    invalid_published = set()
    for hour in audit:
        try:
            key = f"{PREFIX}{hour}/manifest.json"
            manifest, _ = _read_manifest(s3, bucket, key, hour)
            record = scoped[hour]
            raw_uri = f"s3://{bucket}/{PREFIX}{hour}/prices.json.gz"
            if (record["raw_sha256"] != manifest["stored_sha256"]
                    or record["batch_id"] != source_identity(manifest)
                    or record["raw_location"] != raw_uri):
                raise ValueError("Published database lineage differs from S3")
        except Exception as exc:
            invalid_published.add(hour)
            summary["errors"].append({"hour": hour, "error": type(exc).__name__})
            connection.rollback()
    pending = [hour for hour in sorted(manifests) if hour not in published]
    summary["skipped"] = len(set(manifests).intersection(published) - invalid_published)
    attempted = pending[:max_batches]
    completed = 0
    for hour in attempted:
        try:
            with restore_stage(s3, bucket, hour) as (stage, _):
                result = load_stage(stage, connection)
                completed += 1
                if result["skipped"]:
                    summary["skipped"] += 1
                else:
                    summary["published"] += 1
        except Exception as exc:
            connection.rollback()
            summary["errors"].append({"hour": hour, "error": type(exc).__name__})
    summary["remaining"] = len(pending) - completed
    summary["failed"] = len(summary["errors"])
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", help="Inclusive UTC hour, ISO timestamp")
    parser.add_argument("--end", help="Exclusive UTC hour, ISO timestamp")
    parser.add_argument("--max-batches", type=int, default=24)
    args = parser.parse_args()
    try:
        import boto3
        import psycopg
        from botocore.config import Config
        s3 = boto3.client("s3", config=Config(retries={"total_max_attempts": 1}))
        with psycopg.connect(dbname=os.environ.get("PGDATABASE", "cs2")) as connection:
            result = sync_bronze(s3, connection, os.environ.get("BRONZE_BUCKET"),
                                 start=args.start, end=args.end, max_batches=args.max_batches)
    except Exception as exc:
        parser.exit(1, f"Bronze sync failed: {type(exc).__name__}\n")
    print(json.dumps(result, sort_keys=True))
    if result["errors"]:
        return 1
    return 3 if result["missing_hours"] or result["remaining"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
