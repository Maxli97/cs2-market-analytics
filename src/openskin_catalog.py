"""Validate, download and reconcile complete OpenSkin item catalogs (stdlib only)."""

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import time
from urllib.parse import urlencode
import uuid

from src.openskin_raw import decode_json, fetch_json


def validate_page(payload, page, limit, total=None):
    """Reject drift, truncation and invalid source classification, without renaming items."""
    if type(page) is not int or page < 1 or type(limit) is not int or limit < 1:
        raise ValueError("Catalog page and limit must be positive integers")
    if not isinstance(payload, dict):
        raise ValueError("Catalog response must be an object")
    for field, expected in (("page", page), ("limit", limit)):
        if type(payload.get(field)) is not int or payload[field] != expected:
            raise ValueError(f"Unexpected catalog {field}")
    count = payload.get("total")
    if type(count) is not int or count < 0 or (total is not None and count != total):
        raise ValueError("Invalid or changed catalog total")
    if page > max(1, math.ceil(count / limit)):
        raise ValueError("Catalog page exceeds total")
    rows = payload.get("data")
    if not isinstance(rows, list) or len(rows) != min(limit, max(0, count - (page - 1) * limit)):
        raise ValueError("Catalog page is truncated or has unexpected row count")
    names = set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("name"), str) or not row["name"].strip():
            raise ValueError("Catalog item needs a nonempty name")
        if row["name"] in names:
            raise ValueError("Duplicate catalog item name")
        names.add(row["name"])
        for flag in ("is_stattrak", "is_souvenir"):
            if type(row.get(flag)) is not bool:
                raise ValueError(f"Catalog {flag} must be boolean")
    return rows


def reconcile_catalog(items, bulk_names=None):
    """Describe metadata/name differences; name heuristics never replace source flags."""
    names = set()
    differences = {"stattrak": [], "souvenir": []}
    counts = {"stattrak": {"metadata_true": 0, "name_match": 0},
              "souvenir": {"metadata_true": 0, "name_match": 0}}
    for item in items:
        name = item["name"]
        if name in names:
            raise ValueError("Duplicate catalog item name across pages")
        names.add(name)
        for variant, match in (("stattrak", "StatTrak\u2122" in name),
                               ("souvenir", name.startswith("Souvenir "))):
            flag = item.get(f"is_{variant}")
            if type(flag) is not bool:
                raise ValueError(f"Catalog is_{variant} must be boolean")
            counts[variant]["metadata_true"] += flag
            counts[variant]["name_match"] += match
            if flag != match:
                differences[variant].append({"name": name, "type": item.get("type"),
                                             "metadata_flag": flag, "name_match": match})
    result = {"item_count": len(names), "counts": counts, "differences": differences,
              "difference_types": {key: dict(Counter(str(row["type"]) for row in rows))
                                   for key, rows in differences.items()},
              "classification_rule": "Preserve source flags; name matches are diagnostic only."}
    if bulk_names is not None:
        bulk = set(bulk_names)
        result["catalog_only_names"] = sorted(names - bulk)
        result["bulk_only_names"] = sorted(bulk - names)
        result["bulk_name_sets_match"] = names == bulk
    return result


def download_catalog(output_root, base_url="https://api.openskin.dev", delay=2.0,
                     limit=500, fetcher=None):
    """Make serial low-frequency requests; any failure prevents publication of a complete batch."""
    if not math.isfinite(delay) or delay < 1:
        raise ValueError("Catalog request delay must be at least one second")
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("Catalog limit must be between 1 and 500")
    fetcher = fetcher or fetch_json
    output_root = Path(output_root)
    output_root.mkdir(parents=True, exist_ok=True)
    batch_id = datetime.now(timezone.utc).strftime("catalog_%Y%m%dT%H%M%S%fZ") + "_" + uuid.uuid4().hex[:8]
    pending = output_root / (".incomplete-" + batch_id)
    pending.mkdir()
    manifest = {"batch_id": batch_id, "base_url": base_url.rstrip("/"),
                "started_at_utc": datetime.now(timezone.utc).isoformat(),
                "complete": False, "pages": [],
                "consistency_note": "Pagination has no source snapshot token; equal totals do not prove a point-in-time catalog."}
    items = []
    names = set()
    try:
        page, total, pages = 1, None, 1
        while page <= pages:
            if page > 1:
                time.sleep(delay)
            url = manifest["base_url"] + "/v1/items?" + urlencode({"limit": limit, "page": page})
            payload, metadata, wire = fetcher(url)
            filename = f"page_{page:05d}.body"
            (pending / filename).write_bytes(wire)
            record = {"file": filename, "response": metadata,
                      "wire_sha256": hashlib.sha256(wire).hexdigest(), "wire_bytes": len(wire)}
            manifest["pages"].append(record)
            rows = validate_page(payload, page, limit, total)
            if names.intersection(row["name"] for row in rows):
                raise ValueError("Duplicate catalog item name across pages")
            names.update(row["name"] for row in rows)
            items.extend(rows)
            total = payload["total"]
            pages = max(1, math.ceil(total / limit))
            if pages > 1000:
                raise ValueError("Catalog exceeds safety limit of 1000 pages")
            page += 1
        manifest.update({"complete": True, "total": total, "limit": limit,
                         "reconciliation": reconcile_catalog(items)})
    except Exception as exc:
        manifest["error"] = str(exc)
        raise
    finally:
        manifest["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
        (pending / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        load_catalog(pending)
    except Exception as exc:
        manifest.update({"complete": False, "error": str(exc)})
        (pending / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        raise
    target = output_root / batch_id
    pending.rename(target)
    return target


def load_catalog(directory):
    """Replay a complete local catalog and verify raw hashes, pagination and unique names."""
    directory = Path(directory)
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("complete") is not True:
        raise ValueError("Catalog batch is incomplete")
    limit, total = manifest["limit"], manifest["total"]
    if type(limit) is not int or not 1 <= limit <= 500 or type(total) is not int or total < 0:
        raise ValueError("Invalid catalog manifest dimensions")
    pages = manifest["pages"]
    if not isinstance(pages, list) or len(pages) > 1000 or len(pages) != max(1, math.ceil(total / limit)):
        raise ValueError("Incomplete catalog manifest")
    items = []
    for page, record in enumerate(pages, 1):
        expected = f"page_{page:05d}.body"
        if record["file"] != expected:
            raise ValueError("Unexpected catalog raw filename")
        wire = (directory / expected).read_bytes()
        if len(wire) != record["wire_bytes"] or hashlib.sha256(wire).hexdigest() != record["wire_sha256"]:
            raise ValueError("Catalog raw integrity check failed")
        metadata = record.get("response")
        if not isinstance(metadata, dict):
            raise ValueError("Catalog response provenance must be an object")
        for field in ("wire_bytes", "wire_sha256"):
            if field in metadata and metadata[field] != record[field]:
                raise ValueError("Catalog response and raw integrity provenance differ")
        items.extend(validate_page(decode_json(wire), page, limit, total))
    if reconcile_catalog(items) != manifest.get("reconciliation"):
        raise ValueError("Catalog reconciliation differs from raw pages")
    return items


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-root", type=Path, default=Path("data/raw/openskin/catalog"))
    parser.add_argument("--base-url", default="https://api.openskin.dev")
    parser.add_argument("--delay", type=float, default=2.0)
    args = parser.parse_args()
    try:
        print(download_catalog(args.output_root, args.base_url, args.delay))
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Catalog download failed: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
