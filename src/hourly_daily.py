"""One-off, resumable full-catalog hourly reads. Keep daily files only."""
import argparse
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import time
from uuid import uuid4

from src.hourly_sample import _encode, catalog_order, collect_daily, read_daily
from src.openskin_bulk import MARKETS
from src.openskin_history import plan_history
from src.openskin_raw import HTTPError
from src.provider import download


def _pending(path):
    return path.with_name(path.name + ".pending")


def _stage(path, payload):
    temporary = _pending(path)
    with temporary.open("xb") as output:
        output.write(payload)
    if path.exists():
        raise FileExistsError(path)
    return temporary


def _recover(path):
    """Only a final data file commits a page. A checksum alone cannot commit it."""
    if path.exists():
        return
    sidecar = path.with_name(path.name + ".sha256")
    pending = _pending(path)
    if sidecar.exists() and pending.exists():
        if hashlib.sha256(pending.read_bytes()).hexdigest() == sidecar.read_text("ascii").strip():
            pending.rename(path)
            return
    # An interrupted write may have left an incomplete pair, including a
    # hash from an older collector. Preserve it outside the published pages.
    for part in (pending, _pending(sidecar), sidecar):
        if part.exists():
            quarantine = path.parent.parent / "interrupted"
            quarantine.mkdir(exist_ok=True)
            part.rename(quarantine / f"{path.parent.name}-{uuid4().hex}-{part.name}")


def _checkpoint(path, payload):
    digest = hashlib.sha256(payload).hexdigest()
    sidecar = path.with_name(path.name + ".sha256")
    if path.exists():
        if not sidecar.exists():
            raise ValueError("Missing daily checkpoint digest")
        if sidecar.read_text(encoding="ascii").strip() != digest:
            raise ValueError("Daily checkpoint digest mismatch")
    else:
        pending = _stage(path, payload)
        _stage(sidecar, (digest + "\n").encode("ascii")).rename(sidecar)
        pending.rename(path)


def run(catalog, first, last, output, *, seed=None, transport=download, sleep=time.sleep):
    if not 0 <= (last - first).days < 30 or last >= datetime.now(timezone.utc).date():
        raise ValueError("Expected 1–30 closed UTC dates")
    names = catalog_order(catalog)
    output.mkdir(parents=True, exist_ok=True)
    pause = output / "rate-limit.json"
    if pause.exists() or _pending(pause).exists():
        raise RuntimeError("Rate limit pause. Review Retry-After before continuing.")
    counters = dict(checkpoints=0, reused=0, points=0, valid=0, daily=0, bytes=0)
    deadline = time.monotonic() + 2

    def throttled(req):
        nonlocal deadline
        sleep(max(0, deadline - time.monotonic()))
        try:
            return transport(req)
        except HTTPError as exc:
            if exc.status == 429:
                _stage(pause, json.dumps({"at": datetime.now(timezone.utc).isoformat(),
                                           "retry_after": exc.retry_after}).encode()).rename(pause)
            raise
        finally:
            # Parsing and rolling up the previous response counts toward the gap.
            deadline = time.monotonic() + 2

    for start in range(0, len(names), 500):
        page = output / f"page-{start // 500:05d}"
        page.mkdir(exist_ok=True)
        for market in MARKETS:
            req, = plan_history(names[start:start + 500], market, "hourly",
                                first.isoformat(), last.isoformat())
            path = page / (market + ".daily.json.gz")
            _recover(path)
            source = path
            if not path.exists() and start == 0 and seed:
                source = seed / path.name
            if source.exists():
                body = source.read_bytes()
                data = read_daily(body, req, catalog)
                counters["reused"] += 1
            else:
                if shutil.disk_usage(output).free < 512 * 1024**2:
                    raise RuntimeError("Less than 512 MiB of local scratch space available")
                data = collect_daily(req, catalog, throttled)
                body = _encode(data)
            _checkpoint(path, body)
            counters["checkpoints"] += 1
            counters["points"] += data["points"]
            counters["valid"] += data["valid"]
            counters["daily"] += sum(map(len, data["days"].values()))
            counters["bytes"] += len(body)
        print(datetime.now(timezone.utc).isoformat(timespec="seconds"), page.name, counters, flush=True)
    return counters


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog", type=Path)
    parser.add_argument("first", type=date.fromisoformat)
    parser.add_argument("last", type=date.fromisoformat)
    parser.add_argument("output", type=Path)
    parser.add_argument("--seed", type=Path)
    args = parser.parse_args()
    run(args.catalog, args.first, args.last, args.output, seed=args.seed)
