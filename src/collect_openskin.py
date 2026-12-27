"""Collect one immutable local Bronze price batch, or replay a saved response."""

import argparse
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import shutil
import tempfile

from src.openskin_bulk import utc_timestamp, validate_bulk
from src.openskin_raw import decode_json, fetch_json


def digest(body):
    return hashlib.sha256(body).hexdigest()


def verify_batch(path, source_url=None):
    path = Path(path)
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    body = (path / "prices.json.gz").read_bytes()
    version = manifest.get("schema_version")
    if version not in (1, 2) or manifest.get("stored_sha256") != digest(body) or manifest.get("stored_bytes") != len(body):
        raise ValueError("Existing Bronze batch integrity check failed")
    if source_url is not None and manifest.get("source_url") != source_url:
        raise ValueError("Existing hourly batch belongs to a different source")
    if not body.startswith(b"\x1f\x8b"):
        raise ValueError("Bronze body must be gzip")
    summary = validate_bulk(decode_json(body))
    if summary != manifest.get("validation"):
        raise ValueError("Bronze validation summary differs from manifest")
    mode = manifest.get("mode")
    if mode not in ("live", "replay") or "observed_at" not in manifest:
        raise ValueError("Invalid Bronze mode or missing observation provenance")
    recorded = utc_timestamp(manifest.get("recorded_at"))
    observed = utc_timestamp(manifest["observed_at"]) if manifest["observed_at"] is not None else None
    if mode == "live" and observed is None:
        raise ValueError("Live batch requires an observation timestamp")
    if not isinstance(manifest.get("source_url"), str) or not manifest["source_url"]:
        raise ValueError("Missing source URL")
    wire_digest = manifest.get("wire_sha256")
    if not isinstance(wire_digest, str) or len(wire_digest) != 64 or type(manifest.get("wire_bytes")) is not int or manifest["wire_bytes"] <= 0:
        raise ValueError("Missing wire integrity provenance")
    response = manifest.get("http")
    if response is not None:
        if not isinstance(response, dict):
            raise ValueError("HTTP provenance must be an object")
        for field in ("wire_sha256", "wire_bytes"):
            if field in response and response[field] != manifest[field]:
                raise ValueError("HTTP and manifest wire provenance differ")
    if version == 2:
        started = utc_timestamp(manifest.get("collection_started_at"))
        expected_hour = (started if mode == "live" else observed)
        expected_hour = expected_hour.strftime("%Y%m%dT%H0000Z") if expected_hour else None
        if manifest.get("collection_hour") != expected_hour:
            raise ValueError("Collection hour differs from its provenance")
        if recorded < started:
            raise ValueError("Recorded time precedes collection start")
        if mode == "live":
            if observed < started or recorded < observed:
                raise ValueError("Invalid live receipt timestamp ordering")
            if response and "observed_at_utc" in response and utc_timestamp(response["observed_at_utc"]) != observed:
                raise ValueError("HTTP receipt differs from observation time")
    return manifest


def collect(output_root, base_url="https://api.openskin.dev", input_path=None, observed_at=None):
    """Return (batch directory, manifest, skipped); do not refetch a valid hour."""
    root = Path(output_root)
    url = base_url.rstrip("/") + "/v1/prices/all"
    replay = input_path is not None
    started = datetime.now(timezone.utc)
    observed = utc_timestamp(observed_at) if observed_at is not None else None
    if not replay and observed_at is not None:
        raise ValueError("--observed-at is only valid with --input")
    wire = Path(input_path).read_bytes() if replay else None
    slot = started if not replay else observed
    collection_hour = slot.strftime("%Y%m%dT%H0000Z") if slot else None
    if slot is None:
        target = root / "replay" / digest(wire)
    else:
        target = root / "prices" / collection_hour
    if target.exists():
        manifest = verify_batch(target, url)
        if replay and manifest.get("wire_sha256") != digest(wire):
            raise ValueError("Replay conflicts with an existing hourly batch")
        return target, manifest, True
    if replay:
        payload, response = decode_json(wire), None
    else:
        payload, response, wire = fetch_json(url)
        receipt = response.get("observed_at_utc") if isinstance(response, dict) else None
        observed = utc_timestamp(receipt) if receipt is not None else datetime.now(timezone.utc)
    summary = validate_bulk(payload)
    stored = wire if wire.startswith(b"\x1f\x8b") else gzip.compress(wire, mtime=0)
    manifest = {
        "schema_version": 2, "source_url": url, "mode": "replay" if replay else "live",
        "collection_started_at": started.isoformat(), "collection_hour": collection_hour,
        "observed_at": observed.isoformat() if observed else None,
        "recorded_at": datetime.now(timezone.utc).isoformat(), "input_path": str(Path(input_path).resolve()) if replay else None,
        "wire_sha256": digest(wire), "wire_bytes": len(wire),
        "stored_sha256": digest(stored), "stored_bytes": len(stored),
        "validation": summary, "http": response,
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=".incomplete-", dir=target.parent))
    try:
        (temporary / "prices.json.gz").write_bytes(stored)
        (temporary / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        verify_batch(temporary, url)
        try:
            temporary.rename(target)
        except OSError:
            if not target.exists():
                raise
            existing = verify_batch(target, url)
            if existing["wire_sha256"] != manifest["wire_sha256"]:
                raise ValueError("Concurrent collection published a conflicting batch")
            return target, existing, True
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)
    return target, manifest, False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-root", type=Path, default=Path("data/raw/openskin/bronze"))
    parser.add_argument("--base-url", default="https://api.openskin.dev")
    parser.add_argument("--input", type=Path)
    parser.add_argument("--observed-at", help="Original observation time with timezone; replay only")
    args = parser.parse_args()
    try:
        path, manifest, skipped = collect(args.output_root, args.base_url, args.input, args.observed_at)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"Collection failed: {exc}\n")
    print(json.dumps({"batch": str(path), "skipped": skipped, "count": manifest["validation"]["count"]}))


if __name__ == "__main__":
    main()
