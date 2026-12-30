"""Atomically publish the verified 2026-11-29 to 2026-12-28 hourly-derived daily archive."""

import argparse
from collections import Counter
from datetime import date, timedelta
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
from zipfile import ZipFile

from src import audit_hourly_daily as audit
from src.openskin_bulk import MARKETS
from src.openskin_history import plan_history


CATALOG = Path("catalog_20261227T212201773331Z_458bc4a3")
FIRST, LAST = date(2026, 11, 29), date(2026, 12, 28)
DATES = [(FIRST + timedelta(days=i)).isoformat() for i in range(30)]
ITEMS = 47_004
PAGES = (ITEMS + 499) // 500
# Hash the ordered sidecar names and contents. Repacking the ZIP keeps the same revision.
MANIFEST = "45d96625152279ce6a335b6d5187efe9d7ff8a9fe463f4ac73e602346fa3f8f0"
# Independent acceptance counts from STATUS.md: hours, positive hours, days, positive days.
EXPECTED = {
    "steam": (3_000_077, 3_000_077, 499_698, 499_698),
    "skinport": (168_542, 168_542, 96_624, 96_624),
    "buff": (17_699_859, 17_185_279, 775_545, 757_162),
    "youpin": (17_623_541, 17_110_770, 772_218, 753_302),
    "csfloat": (19_791_339, 19_791_339, 865_823, 865_823),
}


def _member(page, market):
    return f"page-{page:05d}/{market}.daily.json.gz"


def _inventory(archive):
    files = {_member(page, market) for page in range(PAGES) for market in MARKETS}
    expected = files | {name + ".sha256" for name in files}
    if len(archive.infolist()) != len(expected) or set(archive.namelist()) != expected:
        raise ValueError("Missing, repeated or unexpected archive entries")
    manifest = hashlib.sha256()
    hashes = {}
    for name in sorted(files):
        sidecar = name + ".sha256"
        if (archive.getinfo(sidecar).file_size != 65
                or not 0 < archive.getinfo(name).file_size <= audit._MAX_FILE):
            raise ValueError("Invalid archive entry size")
        signature = archive.read(sidecar)
        if not re.fullmatch(rb"[a-f0-9]{64}\n", signature):
            raise ValueError("Invalid daily checksum")
        manifest.update(sidecar.encode("ascii") + b" " + signature)
        hashes[name] = signature[:-1].decode("ascii")
        if hashlib.sha256(archive.read(name)).hexdigest() != hashes[name]:
            raise ValueError("Corrupt daily archive member")
    if manifest.hexdigest() != MANIFEST:
        raise ValueError("Daily manifest differs from the audited snapshot")
    return hashes


def _batch(compressed, request, wire_hashes):
    with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as source:
        body = source.read(audit._MAX_FILE + 1)
    if len(body) > audit._MAX_FILE:
        raise ValueError("Oversized decoded daily file")
    data = json.loads(body.decode("utf-8"), object_pairs_hook=audit._unique)
    received = audit._metadata(data, CATALOG, request, wire_hashes)
    stats = audit._stats(DATES)
    audit._batch(data, stats, Counter(), Counter())
    audit._summarize(stats)
    return data, received, stats


def _copy(db, archive, hashes, run, names):
    wire_hashes = set()
    for page in range(PAGES):
        group = names[page * 500:(page + 1) * 500]
        for market in MARKETS:
            request, = plan_history(group, market, "hourly", DATES[0], DATES[-1])
            key = _member(page, market)
            compressed = archive.read(key)
            if hashlib.sha256(compressed).hexdigest() != hashes[key]:
                raise ValueError("Archive changed after validation")
            data, received, stats = _batch(compressed, request, wire_hashes)
            db.execute("""INSERT INTO provider.candle_batch
                (run_id,page,market_code,request,request_id,wire_sha256,daily_sha256,received_at,
                 wire_bytes,daily_bytes,points,valid,daily_rows,valid_days)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (run, page, market, json.dumps(request), data["request_id"], data["wire_sha256"],
                 hashes[key], received, data["wire_bytes"], len(compressed), stats["points"],
                 stats["valid"], stats["daily_rows"], stats["valid_days"]))
            with db.cursor().copy("""COPY provider.candle_series
                    (run_id,page,market_code,market_hash_name,samples) FROM STDIN""") as stream:
                for name, days in data["days"].items():
                    stream.write_row((run, page, market, name, json.dumps(days, separators=(",", ":"))))
        if (page + 1) % 10 == 0:
            print("Validated pages", page + 1, "of", PAGES, flush=True)


def _verify(db, run):
    """Check stored batch counters and independently count the retained JSONB days."""
    batches = db.execute("""SELECT market_code,count(*),sum(points),sum(valid),sum(daily_rows),
        sum(valid_days) FROM provider.candle_batch WHERE run_id=%s GROUP BY market_code""",
        (run,)).fetchall()
    if {m: (n, *counts) for m, n, *counts in batches} != {m: (PAGES, *v) for m, v in EXPECTED.items()}:
        raise ValueError("Batch or market counts differ from the audited snapshot")
    series = db.execute("""SELECT s.market_code,count(*),count(i.market_hash_name)
        FROM provider.candle_series s LEFT JOIN core.dim_item i USING (market_hash_name)
        WHERE s.run_id=%s GROUP BY s.market_code""", (run,)).fetchall()
    if {m: (n, matched) for m, n, matched in series} != {m: (ITEMS, ITEMS) for m in MARKETS}:
        raise ValueError("Stored series do not cover the complete catalog")
    days = db.execute("""SELECT s.market_code,sum((d.value->>'hours')::int),
        sum((d.value->>'valid')::int),count(*),count(*) FILTER (WHERE (d.value->>'valid')::int>0)
        FROM provider.candle_series s CROSS JOIN LATERAL jsonb_each(s.samples) d
        WHERE s.run_id=%s GROUP BY s.market_code""", (run,)).fetchall()
    if {m: tuple(counts) for m, *counts in days} != EXPECTED:
        raise ValueError("Stored daily and hourly totals do not reconcile")
    totals = map(sum, zip(*EXPECTED.values()))
    return dict(zip(("hours", "valid_hours", "daily_rows", "valid_days"), totals))


def load(db, path, sha256):
    """Use a single transaction and a dedicated lock independent of hourly ETL."""
    with Path(path).open("rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024**2), b""):
            digest.update(chunk)
        if digest.hexdigest() != sha256:
            raise ValueError("Archive SHA-256 mismatch")
        with ZipFile(stream) as archive:
            hashes = _inventory(archive)
            with db.transaction():
                if not db.execute("SELECT pg_try_advisory_xact_lock(20261227,3)").fetchone()[0]:
                    raise RuntimeError("Another candle publication is active")
                names = [r[0] for r in db.execute("SELECT market_hash_name FROM core.dim_item")]
                if len(names) != ITEMS or len(set(names)) != ITEMS:
                    raise ValueError("Expected the complete exact catalog")
                existing = db.execute("""SELECT id,first_day,last_day,catalog,completed_at
                    FROM provider.candle_run WHERE manifest_sha256=%s""", (MANIFEST,)).fetchone()
                if existing:
                    if existing[1:4] != (FIRST, LAST, CATALOG.name) or existing[4] is None:
                        raise ValueError("Unexpected prior revision")
                    run = existing[0]
                else:
                    names.sort(key=lambda name: hashlib.sha256(name.encode("utf-8")).digest())
                    run = db.execute("""INSERT INTO provider.candle_run
                        (first_day,last_day,catalog,archive_sha256,manifest_sha256)
                        VALUES (%s,%s,%s,%s,%s) RETURNING id""",
                        (FIRST, LAST, CATALOG.name, sha256, MANIFEST)).fetchone()[0]
                    _copy(db, archive, hashes, run, names)
                counts = _verify(db, run)
                if not existing:
                    db.execute("UPDATE provider.candle_run SET completed_at=clock_timestamp() WHERE id=%s",
                               (run,))
                return dict(revision=run, reused=bool(existing), batches=len(hashes),
                            series=len(names) * len(MARKETS), **counts)


def main():
    import psycopg
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("sha256")
    args = parser.parse_args()
    with psycopg.connect(dbname=os.getenv("PGDATABASE", "cs2"), host="/var/run/postgresql",
                         user="cs2_loader", autocommit=True) as db:
        result = load(db, args.archive, args.sha256)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
