"""Hourly Lambda Bronze collection with immutable S3 publication and recovery.

Only a manifest marks a published batch. The raw object's metadata retains the
exact manifest so a retry can finish a raw-only batch without refetching prices.
Keep Lambda/EventBridge retries disabled. Only a transient price GET may retry once.
"""

import base64
from datetime import datetime, timezone
import gzip
import http.client
import io
import json
import os
from pathlib import Path
import tempfile
import time

from src.collect_openskin import digest, verify_batch
from src.openskin_bulk import utc_timestamp, validate_bulk
from src.openskin_raw import HTTPError, MAX_WIRE_BYTES, fetch_json

SOURCE_URL = "https://api.openskin.dev/v1/prices/all"
MAX_MANIFEST_BYTES = 65536
MANIFEST_METADATA = "bronze-manifest"
PAUSE_KEY = "openskin/control/rate-limited.json"


def _json(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode()


def _code(exc):
    return str(getattr(exc, "response", {}).get("Error", {}).get("Code", ""))


def _get(s3, bucket, key, maximum):
    try:
        result = s3.get_object(Bucket=bucket, Key=key)
    except Exception as exc:
        if _code(exc) in ("NoSuchKey", "404", "NotFound"):
            return None
        raise
    stream = result["Body"]
    try:
        body = stream.read(maximum + 1)
    finally:
        stream.close()
    if len(body) > maximum or result.get("ContentLength", len(body)) != len(body):
        raise ValueError("S3 object size is invalid")
    return body, result.get("Metadata", {})


def _metadata(manifest):
    encoded = base64.b64encode(gzip.compress(_json(manifest), mtime=0)).decode("ascii")
    if len(encoded) + len(MANIFEST_METADATA) > 1900:
        raise ValueError("Bronze manifest exceeds raw metadata safety limit")
    return {MANIFEST_METADATA: encoded}


def _manifest_from_metadata(metadata):
    encoded = metadata.get(MANIFEST_METADATA)
    if not isinstance(encoded, str) or len(encoded) > 1900:
        raise ValueError("Raw object lacks bounded recovery provenance")
    compressed = base64.b64decode(encoded, validate=True)
    with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as stream:
        decoded = stream.read(MAX_MANIFEST_BYTES + 1)
    if len(decoded) > MAX_MANIFEST_BYTES:
        raise ValueError("Recovery provenance exceeds safety limit")
    return json.loads(decoded)


def _verify(raw, manifest, hour):
    if manifest.get("schema_version") != 2 or manifest.get("mode") != "live" or manifest.get("collection_hour") != hour:
        raise ValueError("Unexpected S3 batch identity")
    with tempfile.TemporaryDirectory(prefix="openskin-verify-") as folder:
        directory = Path(folder)
        (directory / "prices.json.gz").write_bytes(raw)
        (directory / "manifest.json").write_bytes(_json(manifest))
        verify_batch(directory, SOURCE_URL)


def _publish_manifest(s3, bucket, key, manifest):
    encoded = _json(manifest)
    try:
        s3.put_object(Bucket=bucket, Key=key, Body=encoded,
                      ContentType="application/json", IfNoneMatch="*")
    except Exception as exc:
        if _code(exc) not in ("PreconditionFailed", "412", "ConditionalRequestConflict", "409"):
            raise
        winner = _get(s3, bucket, key, MAX_MANIFEST_BYTES)
        if winner is None or json.loads(winner[0]) != manifest:
            raise ValueError("Concurrent manifest differs from immutable raw provenance") from exc


def _fetch_for_slot(s3, bucket, hour, fetch, remaining_ms):
    """Retry only the network read, leaving time for validation and publication."""
    try:
        return fetch(SOURCE_URL)
    except (HTTPError, TimeoutError, ConnectionError, http.client.IncompleteRead) as exc:
        if isinstance(exc, HTTPError) and (exc.status not in (500, 502, 503, 504)
                                           or exc.retry_after is not None):
            raise
        if remaining_ms and remaining_ms() < 27_000:
            raise
        time.sleep(2)
        if _get(s3, bucket, PAUSE_KEY, 4096) is not None:
            raise RuntimeError("Collection paused during retry backoff") from exc
        # Leave 20 seconds for validation and S3, with at least 5 for the GET.
        timeout = min(45, remaining_ms() // 1000 - 20) if remaining_ms else 45
        if timeout < 5 or datetime.now(timezone.utc).strftime("%Y%m%dT%H0000Z") != hour:
            raise
        return fetch(SOURCE_URL, timeout=timeout)


def collect_s3(s3, bucket, event=None, now=None, fetcher=None, *, remaining_ms=None):
    """One invocation; recover an existing scheduled slot, never backdate new data."""
    if not isinstance(bucket, str) or not bucket.strip():
        raise ValueError("BRONZE_BUCKET is required")
    started = now or datetime.now(timezone.utc)
    if started.tzinfo is None:
        raise ValueError("Invocation start must have a timezone")
    started = started.astimezone(timezone.utc)
    scheduled = utc_timestamp(event["time"]) if event and "time" in event else started
    hour = scheduled.strftime("%Y%m%dT%H0000Z")
    prefix = f"openskin/prices/{hour}/"
    manifest_key, raw_key = prefix + "manifest.json", prefix + "prices.json.gz"
    published = _get(s3, bucket, manifest_key, MAX_MANIFEST_BYTES)
    existing = _get(s3, bucket, raw_key, MAX_WIRE_BYTES)
    if published is not None and existing is None:
        raise ValueError("Published manifest has no immutable raw object")
    skipped, recovered = published is not None, False
    if existing is not None:
        stored, metadata = existing
        manifest = _manifest_from_metadata(metadata)
        _verify(stored, manifest, hour)
        if published is not None:
            if json.loads(published[0]) != manifest:
                raise ValueError("Published manifest differs from raw recovery provenance")
        else:
            _publish_manifest(s3, bucket, manifest_key, manifest)
            recovered = True
    else:
        if hour != started.strftime("%Y%m%dT%H0000Z"):
            raise ValueError("Cannot fetch a current price snapshot for a missing historical slot")
        payload, response, wire = _fetch_for_slot(s3, bucket, hour, fetcher or fetch_json, remaining_ms)
        requested = utc_timestamp(response["requested_at_utc"]) if "requested_at_utc" in response else started
        if requested.strftime("%Y%m%dT%H0000Z") != hour:
            raise ValueError("Actual request started outside the scheduled hour")
        summary = validate_bulk(payload)
        del payload
        observed = utc_timestamp(response["observed_at_utc"])
        stored = wire if wire.startswith(b"\x1f\x8b") else gzip.compress(wire, mtime=0)
        # Limit provenance to fields required for schema-v2 receipt and integrity.
        http = {key: response[key] for key in ("url", "http_status", "requested_at_utc",
                "observed_at_utc", "wire_bytes", "wire_sha256") if key in response}
        manifest = {"schema_version": 2, "source_url": SOURCE_URL, "mode": "live",
                    "collection_started_at": started.isoformat(), "collection_hour": hour,
                    "observed_at": observed.isoformat(), "recorded_at": datetime.now(timezone.utc).isoformat(),
                    "input_path": None, "wire_sha256": digest(wire), "wire_bytes": len(wire),
                    "stored_sha256": digest(stored), "stored_bytes": len(stored),
                    "validation": summary, "http": http}
        _verify(stored, manifest, hour)
        try:
            s3.put_object(Bucket=bucket, Key=raw_key, Body=stored, ContentType="application/gzip",
                          Metadata=_metadata(manifest), IfNoneMatch="*")
        except Exception as exc:
            if _code(exc) not in ("PreconditionFailed", "412", "ConditionalRequestConflict", "409"):
                raise
            winner = _get(s3, bucket, raw_key, MAX_WIRE_BYTES)
            if winner is None:
                raise ValueError("Concurrent raw write has no recoverable winner") from exc
            stored, metadata = winner
            manifest = _manifest_from_metadata(metadata)
            _verify(stored, manifest, hour)
            recovered = True
        _publish_manifest(s3, bucket, manifest_key, manifest)
    return {"hour": hour, "items": manifest["validation"]["count"],
            "skipped": skipped, "recovered": recovered}


def run_scheduled(s3, bucket, event, *, remaining_ms=None):
    # Pause even the next scheduled request after a rate limit. Only an operator
    # reviewing the upstream response can remove the marker and resume polling.
    if _get(s3, bucket, PAUSE_KEY, 4096) is not None:
        raise RuntimeError("Collection paused after HTTP 429. Review the control marker.")
    try:
        return collect_s3(s3, bucket, event, remaining_ms=remaining_ms)
    except HTTPError as exc:
        if exc.status == 429:
            marker = {"at": datetime.now(timezone.utc).isoformat(), "retry_after": exc.retry_after}
            s3.put_object(Bucket=bucket, Key=PAUSE_KEY, Body=_json(marker),
                          ContentType="application/json", IfNoneMatch="*")
        raise


def handler(event, context):
    import boto3
    from botocore.config import Config

    # S3 conflicts are resolved by reading the winner, never blindly retrying.
    s3 = boto3.client("s3", config=Config(retries={"total_max_attempts": 1}))
    result = run_scheduled(s3, os.environ["BRONZE_BUCKET"], event,
                           remaining_ms=context.get_remaining_time_in_millis)
    print(json.dumps(result, sort_keys=True))
    return result
