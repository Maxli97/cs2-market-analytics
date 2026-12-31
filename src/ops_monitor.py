"""Collect host-local, restricted V4.2 health samples without any AWS API."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import NamedTemporaryFile

from dashboard.ops_quality import collect
from dashboard.sql_tools import ReadOnlyTools
from src import ops_private

ROOT = Path("/var/lib/cs2-ops")
RISK = Path("/var/lib/cs2-risk")
RECOVERY = Path("/var/lib/cs2-recovery")
GIB = 1024 ** 3
_STATS = """SELECT pg_database_size(current_database()) AS db_bytes,
 pg_total_relation_size('core.fact_price_history') AS history_bytes,
 pg_total_relation_size('marts.agg_price_daily') AS daily_bytes,
 (SELECT count(*) FROM pg_stat_activity WHERE datname=current_database()) AS connections,
 current_setting('max_connections')::integer AS connection_limit LIMIT 1"""


def read(path):
    try:
        with path.open("rb") as f:
            doc = json.loads(f.read(1_000_001))
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def series(previous, current):
    """One latest sample per UTC hour for 31 days. Do not interpolate downtime."""
    slots = {r["checked"][:13]: r for r in previous if isinstance(r, dict)
             and isinstance(r.get("checked"), str) and r["checked"] <= current["checked"]}
    slots[current["checked"][:13]] = current
    return [slots[k] for k in sorted(slots)[-744:] if (
        datetime.fromisoformat(current["checked"]) - datetime.fromisoformat(slots[k]["checked"])
    ).total_seconds() < 31 * 86400]


def _service(name):
    try:
        reply = subprocess.run(["systemctl", "is-active", name], text=True,
            capture_output=True, timeout=3, check=False).stdout.strip()
        return reply if reply in ("active", "inactive", "activating", "failed") else "unknown"
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"


def refresh(root, risk, tools, now, *, private_backup=False):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = root / "health.json"
    now = now.astimezone(timezone.utc)
    quality = collect(tools, now)
    disk = shutil.disk_usage(root)
    stats = dict(checked=now.isoformat(), total=disk.total, free=disk.free)
    try:
        row, = tools._query(_STATS)
        stats.update({k: int(row[k]) for k in ("db_bytes", "history_bytes", "daily_bytes",
                                               "connections", "connection_limit")})
    except Exception:
        stats["db_bytes"] = None
    stats["tested"] = quality["hourly"].get("tested")
    stats["eligible"] = quality["quotes"].get("eligible")
    previous = read(path)
    summary = read(risk / "latest.json")
    doc = dict(quality=quality, samples=series(previous.get("samples", []), stats),
               scheduler=_service("cs2-airflow-scheduler.service"),
               risk_timer=_service("cs2-risk.timer"), risk_checked=summary.get("checked"),
               journal=summary.get("journal"))
    with NamedTemporaryFile(dir=root, delete=False) as f:
        f.write(json.dumps(doc, allow_nan=False, separators=(",", ":")).encode())
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)
    if private_backup:
        report = ops_private.backup(root, risk, datetime.now(timezone.utc))
        if report["state"] != "ok":
            raise RuntimeError("Private backup verification failed")
    return doc


if __name__ == "__main__":
    result = refresh(ROOT, RISK, ReadOnlyTools(), datetime.now(timezone.utc), private_backup=True)
    quality = result["quality"]
    print("V4.2", quality["status"], {key: quality[key]["status"] for key in ("hourly","quotes","daily")})
    if quality["status"] == "error" or result["samples"][-1]["db_bytes"] is None:
        raise SystemExit("Review quality coverage")
