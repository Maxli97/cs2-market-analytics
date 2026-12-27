"""Normalize a verified local Bronze batch into immutable PostgreSQL-ready JSONL."""

import argparse
from datetime import datetime, timezone
from decimal import Decimal
import gzip
import hashlib
import io
import json
from pathlib import Path
import shutil
import tempfile

from src.collect_openskin import digest, verify_batch
from src.openskin_bulk import MARKETS, utc_timestamp
from src.openskin_raw import MAX_JSON_BYTES


TRANSFORM_VERSION = "1"


def source_identity(manifest):
    observed = manifest["observed_at"]
    slot = manifest.get("collection_hour")
    if slot is None and observed is not None:
        slot = utc_timestamp(observed).strftime("%Y%m%dT%H0000Z")
    identity = {"source_url": manifest["source_url"], "mode": manifest["mode"],
                "collection_hour": slot, "wire_sha256": manifest["wire_sha256"]}
    return digest(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode())


def amount(quote, field):
    if field not in quote:
        return None, "missing"
    value = quote[field]
    if value is None:
        return None, "null"
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        raise ValueError(f"{field}: expected a decimal JSON number or null")
    value = Decimal(value)
    if not value.is_finite():
        raise ValueError(f"{field}: non-finite number")
    return str(value), "positive" if value > 0 else "negative" if value < 0 else "zero"


def currency(quote, field):
    value = quote.get(field)
    if value is not None and (not isinstance(value, str) or not value.strip()):
        raise ValueError(f"{field}: expected a nonempty currency string or null")
    return value


def normalize_rows(payload, manifest, batch_id):
    """Yield five status-bearing rows per name; monetary values are exact strings."""
    observed = manifest["observed_at"]
    provenance = ("unknown" if observed is None else "supplied_original" if manifest["mode"] == "replay"
                  else "receipt" if manifest["schema_version"] == 2 else "legacy_request_start")
    for name, item in payload["data"].items():
        for market in MARKETS:
            market_state = "missing" if market not in item else "null" if item[market] is None else "present"
            quote = item.get(market) or {}
            native = quote.get("native_currency")
            if native is not None and not isinstance(native, dict):
                raise ValueError("native_currency must be an object or null")
            native = native or {}
            ask, ask_state = amount(quote, "ask")
            bid, bid_state = amount(quote, "highest_bid" if market == "csfloat" else "bid")
            native_ask, native_ask_state = amount(native, "ask")
            native_bid, native_bid_state = amount(native, "bid")
            source_time = quote.get("updated_at")
            yield {"batch_id": batch_id, "market_hash_name": name, "market_code": market,
                   "market_state": market_state, "ask": ask, "ask_state": ask_state,
                   "bid": bid, "bid_state": bid_state, "currency": currency(quote, "currency"),
                   "native_ask": native_ask, "native_ask_state": native_ask_state,
                   "native_bid": native_bid, "native_bid_state": native_bid_state,
                   "native_currency": currency(native, "code"),
                   "source_updated_at_raw": source_time,
                   "source_updated_at": utc_timestamp(source_time).isoformat() if source_time is not None else None,
                   "payload_updated_at_raw": payload["updated_at"],
                   "observed_at": observed, "observation_provenance": provenance,
                   "collection_hour": manifest.get("collection_hour"),
                   "raw_sha256": manifest["stored_sha256"], "transform_version": TRANSFORM_VERSION}


def verify_stage(path, expected=None):
    path = Path(path)
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("schema_version") != 1 or manifest.get("transform_version") != TRANSFORM_VERSION:
        raise ValueError("Unsupported staging manifest version")
    if expected is not None and any(manifest.get(key) != value for key, value in expected.items()):
        raise ValueError("Staging lineage conflicts with source batch")
    checksum, count, size = hashlib.sha256(), 0, 0
    with (path / "quotes.jsonl").open("rb") as stream:
        for line in stream:
            checksum.update(line)
            size += len(line)
            count += 1
    if (checksum.hexdigest() != manifest.get("rows_sha256") or count != manifest.get("row_count")
            or size != manifest.get("rows_bytes")):
        raise ValueError("Staging rows integrity check failed")
    return manifest


def stage_batch(batch, output_root="data/staging/openskin", *, live_hour=None, source_url=None):
    """Return (staging directory, manifest, skipped); never load a database."""
    batch = Path(batch)
    source = verify_batch(batch, source_url)
    if live_hour is not None and (
        source["schema_version"] != 2 or source["mode"] != "live" or source["collection_hour"] != live_hour
    ):
        raise ValueError(f"Expected a verified live Bronze batch for {live_hour}")
    batch_id = source_identity(source)
    expected = {"schema_version": 1, "transform_version": TRANSFORM_VERSION, "batch_id": batch_id,
                "source_url": source["source_url"], "source_mode": source["mode"],
                "raw_sha256": source["stored_sha256"], "wire_sha256": source["wire_sha256"],
                "bronze_schema_version": source["schema_version"], "observed_at": source["observed_at"],
                "collection_hour": source.get("collection_hour"),
                "row_count": source["validation"]["count"] * len(MARKETS),
                "amount_encoding": "decimal_string"}
    target = Path(output_root) / f"v{TRANSFORM_VERSION}" / batch_id
    if target.exists():
        return target, verify_stage(target, expected), True
    # Recheck the exact bytes used below, closing the gap after Bronze verification.
    wire = (batch / "prices.json.gz").read_bytes()
    if digest(wire) != source["stored_sha256"]:
        raise ValueError("Bronze body changed during staging")
    with gzip.GzipFile(fileobj=io.BytesIO(wire)) as stream:
        decoded = stream.read(MAX_JSON_BYTES + 1)
    if len(decoded) > MAX_JSON_BYTES:
        raise ValueError("Decoded Bronze exceeds size limit")
    payload = json.loads(decoded.decode("utf-8"), parse_float=Decimal)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=".incomplete-", dir=target.parent))
    try:
        checksum, count, size = hashlib.sha256(), 0, 0
        with (temporary / "quotes.jsonl").open("wb") as stream:
            for row in normalize_rows(payload, source, batch_id):
                encoded = (json.dumps(row, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")
                stream.write(encoded)
                checksum.update(encoded)
                size += len(encoded)
                count += 1
        if count != expected["row_count"]:
            raise ValueError("Staging row count does not match Bronze item/market grain")
        manifest = {**expected, "rows_sha256": checksum.hexdigest(), "rows_bytes": size,
                    "raw_location": str(batch.resolve()), "staged_at": datetime.now(timezone.utc).isoformat()}
        (temporary / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        verify_stage(temporary, expected)
        try:
            temporary.rename(target)
        except OSError:
            if not target.exists():
                raise
            existing = verify_stage(target, expected)
            if existing["rows_sha256"] != manifest["rows_sha256"]:
                raise ValueError("Concurrent staging published conflicting rows")
            return target, existing, True
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)
    return target, manifest, False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, default=Path("data/staging/openskin"))
    args = parser.parse_args()
    try:
        path, manifest, skipped = stage_batch(args.batch, args.output_root)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"Staging failed: {exc}\n")
    print(json.dumps({"staging": str(path), "rows": manifest["row_count"], "skipped": skipped}))


if __name__ == "__main__":
    main()
