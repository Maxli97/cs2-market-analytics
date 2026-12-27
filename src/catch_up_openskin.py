"""Stage completed local live collection hours, including gaps from earlier runs."""

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from src.openskin_bulk import utc_timestamp
from src.stage_openskin import stage_batch


def stage_hours(bronze_root, output_root, start, end, *, base_url="https://api.openskin.dev"):
    """Process [start, end) by UTC request hour. Never fetch a replacement for a gap."""
    first, stop = utc_timestamp(start), utc_timestamp(end)
    if any(t.minute or t.second or t.microsecond for t in (first, stop)) or first >= stop:
        raise ValueError("Expected an increasing range aligned to whole UTC hours")
    if stop > datetime.now(timezone.utc):
        raise ValueError("Only completed collection hours can be staged")

    source_url = base_url.rstrip("/") + "/v1/prices/all"
    result = {"staged": 0, "skipped": 0, "new_rows": 0, "missing": []}
    current = first
    while current < stop:
        slot = current.strftime("%Y%m%dT%H0000Z")
        batch = Path(bronze_root) / "prices" / slot
        # Only an absent slot is a gap. A partially written or corrupt batch must fail.
        try:
            batch.stat()
        except FileNotFoundError:
            result["missing"].append(slot)
        else:
            _, manifest, skipped = stage_batch(batch, output_root, live_hour=slot, source_url=source_url)
            if skipped:
                result["skipped"] += 1
            else:
                result["staged"] += 1
                result["new_rows"] += manifest["row_count"]
        current += timedelta(hours=1)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bronze-root", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, default=Path("data/staging/openskin"))
    parser.add_argument("--start", required=True, help="Inclusive ISO timestamp with time zone")
    parser.add_argument("--end", required=True, help="Exclusive ISO timestamp with time zone")
    parser.add_argument("--base-url", default="https://api.openskin.dev", help="Expected source, offline only")
    args = parser.parse_args()
    try:
        result = stage_hours(args.bronze_root, args.output_root, args.start, args.end, base_url=args.base_url)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"Catch-up failed: {exc}\n")
    print(json.dumps(result))
    if result["missing"]:
        parser.exit(2)


if __name__ == "__main__":
    main()
