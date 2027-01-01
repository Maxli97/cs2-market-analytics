"""Host-only logical backups and a disposable PostgreSQL recovery drill."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
from tempfile import TemporaryDirectory, NamedTemporaryFile
from time import monotonic, sleep


ROOT = Path("/var/lib/cs2-recovery")
BIN = Path("/usr/lib/postgresql/16/bin")
SOCKET = "/var/run/postgresql"
PORT = 55442
GIB = 1024 ** 3
RESERVE = 20 * GIB
MANDATORY = {"core.fact_price_history", "core.dim_item", "core.dim_market",
             "core.price_latest", "marts.agg_price_daily", "ops.ingestion_batch",
             "provider.annual_series", "provider.roll_series", "provider.annual_batch"}
# Never pass the loader environment, AWS credentials or secret settings into a dump.
ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8", "PGCONNECT_TIMEOUT": "5"}


def _time():
    return datetime.now(timezone.utc).isoformat()


def _sha(path):
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write(path, value):
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(json.dumps(value, allow_nan=False, sort_keys=True).encode())
        f.flush()
        os.fsync(f.fileno())
        os.fchmod(f.fileno(), 0o640)
    os.replace(f.name, path)


def _read(path):
    try:
        return json.loads(path.read_bytes())
    except FileNotFoundError:
        return {}


def _space(size, free, drill=False):
    # The first restore is intentionally conservative. It includes local WAL,
    # temporary index files and a reserve for the regular warehouse.
    estimate = (2 * size + 2 * GIB) if drill else (size // 3 + 2 * GIB)
    if size <= 0 or free < RESERVE + estimate:
        raise OSError("Insufficient headroom for local recovery")
    return free - RESERVE - 2 * GIB


def _run(args, timeout, *, cap=None):
    def limit():
        import resource
        resource.setrlimit(resource.RLIMIT_FSIZE, (cap, cap))

    subprocess.run([str(x) for x in args], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   env=ENV, check=True, timeout=timeout, preexec_fn=limit if cap else None)


def _connect(folder=SOCKET, port=5432, db="cs2"):
    import psycopg
    return psycopg.connect(host=str(folder), port=port, dbname=db, user="cs2_loader",
        connect_timeout=5, options="-c default_transaction_read_only=on -c lock_timeout=3000 "
        "-c statement_timeout=180000 -c max_parallel_workers_per_gather=0")


def _manifest(db):
    """Full table counts plus stable batch identities from the same MVCC snapshot."""
    from psycopg import sql

    if not db.execute("SHOW transaction_read_only").fetchone()[0] == "on":
        raise PermissionError("Expected read-only transaction")
    tables = db.execute("""SELECT schemaname,tablename FROM pg_tables
        WHERE schemaname NOT IN ('pg_catalog','information_schema')
        AND schemaname NOT LIKE 'pg_temp_%' ORDER BY 1,2 LIMIT 101""").fetchall()
    if len(tables) > 100 or not MANDATORY <= {f"{s}.{t}" for s,t in tables}:
        raise ValueError("Unexpected project database")
    counts = {}
    for schema, table in tables:
        q = sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(schema, table))
        counts[f"{schema}.{table}"] = db.execute(q).fetchone()[0]
    evidence = db.execute("""SELECT batch_id,rows_sha256,raw_sha256,row_count,collection_hour,
        status,tested_at IS NOT NULL FROM ops.ingestion_batch ORDER BY batch_key""")
    receipts = sha256()
    for record in evidence:
        receipts.update(json.dumps(record).encode() + b"\n")
    for record in db.execute("""SELECT run_id,ordinal,request_id,wire_sha256,daily_sha256
                                FROM provider.annual_batch ORDER BY run_id,ordinal"""):
        receipts.update(json.dumps(record).encode() + b"\n")
    latest = db.execute("""SELECT max(observed_at),count(*) FILTER (WHERE tested_at IS NULL)
                           FROM ops.ingestion_batch WHERE status='published'""").fetchone()
    if not latest[0] or latest[1] or not all(counts[k] for k in MANDATORY):
        raise ValueError("Unverified or empty project state")
    return {"tables": counts, "receipts": receipts.hexdigest(),
            "latest": latest[0].astimezone(timezone.utc).isoformat()}


def _slot(root, name):
    if name not in ("a", "b"):
        raise ValueError("Invalid local archive slot")
    folder = root / "archives"
    if folder.is_symlink():
        raise ValueError("Expected a private archive directory")
    return folder / (name + ".dump")


def _check_rotation(target, previous):
    """Only replace a prior V4.2 generation in the inactive slot."""
    manifest = target.with_suffix(".json")
    if target.is_symlink() or manifest.is_symlink():
        raise ValueError("Unexpected archive link")
    if not target.exists() and not manifest.exists():
        return
    old = _read(manifest)
    if (not previous or previous.get("slot") not in ("a", "b")
            or previous["slot"] == target.stem or old.get("slot") != target.stem
            or not MANDATORY.issubset(old.get("tables", {}))
            or not target.is_file() or target.stat().st_size != old.get("bytes")
            or _sha(target) != old.get("sha256")):
        raise ValueError("Refusing to replace an unrecognized archive")


def backup(root, previous):
    """Keep the previous good generation until a new archive passes inspection."""
    slot = "b" if previous.get("slot") == "a" else "a"
    path = _slot(root, slot)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    _check_rotation(path, previous)
    start = monotonic()
    with TemporaryDirectory(dir=path.parent) as tmp:
        target = Path(tmp) / "new.dump"
        with _connect() as db:
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            snapshot, size = db.execute(
                "SELECT pg_export_snapshot(), pg_database_size(current_database())").fetchone()
            cap = _space(size, shutil.disk_usage(root).free)
            manifest = _manifest(db)
            _run([BIN / "pg_dump", "-h", SOCKET, "-p", "5432", "-U", "cs2_loader",
                  "-w", "-Fc", "-Z", "1", "--no-owner", "--no-acl", "--lock-wait-timeout=3000",
                  "--snapshot", snapshot, "-f", target, "cs2"], 1450, cap=cap)
        _run([BIN / "pg_restore", "--list", target], 45)
        length = target.stat().st_size
        if not length or shutil.disk_usage(root).free < RESERVE:
            raise OSError("Archive size limit")
        result = dict(slot=slot, bytes=length, sha256=_sha(target), database_bytes=size,
                      created=_time(), elapsed=round(monotonic()-start, 2), **manifest)
        os.replace(target, path)
        _write(path.with_suffix(".json"), result)
    return result


@contextmanager
def _scratch(root):
    """The scratch postmaster has its own data directory and no TCP listener."""
    with TemporaryDirectory(dir=root / "archives", prefix="drill-") as tmp:
        folder = Path(tmp)
        data = folder / "pgdata"
        _run([BIN / "initdb", "-D", data, "-U", "cs2_loader", "--auth-local=peer",
              "--auth-host=reject", "--no-locale", "-E", "UTF8", "--no-sync"], 60)
        proc = subprocess.Popen([str(BIN / "postgres"), "-D", str(data), "-p", str(PORT),
                "-k", str(folder), "-c", "listen_addresses=", "-c", "shared_buffers=128MB",
                "-c", "maintenance_work_mem=128MB", "-c", "max_parallel_maintenance_workers=0",
                "-c", "max_wal_size=768MB", "-c", "autovacuum=off",
                "-c", "fsync=off", "-c", "synchronous_commit=off", "-c", "full_page_writes=off"],
                env=ENV, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        try:
            for _ in range(120):
                if proc.poll() is not None:
                    raise RuntimeError("Isolated database startup failed")
                if (folder / f".s.PGSQL.{PORT}").is_socket():
                    result = subprocess.run([str(BIN / "pg_isready"), "-h", str(folder),
                        "-p", str(PORT), "-d", "postgres", "-U", "cs2_loader"],
                        env=ENV, stdout=subprocess.DEVNULL, timeout=6)
                    if result.returncode == 0:
                        break
                sleep(.25)
            else:
                raise TimeoutError("Isolated database readiness")
            with _connect(folder, PORT, "postgres") as db:
                directory, listen = db.execute(
                    "SELECT current_setting('data_directory'),current_setting('listen_addresses')").fetchone()
                if Path(directory).resolve() != data.resolve() or listen:
                    raise PermissionError("Unexpected database target")
            yield folder
        finally:
            if proc.poll() is None:
                proc.send_signal(signal.SIGINT)
                try:
                    proc.wait(timeout=40)
                except subprocess.TimeoutExpired:
                    proc.send_signal(signal.SIGQUIT)
                    proc.wait(timeout=20)


def drill(root, receipt):
    start = monotonic()
    path = _slot(root, receipt["slot"])
    if (not path.is_file() or path.is_symlink() or _read(path.with_suffix(".json")) != receipt
            or path.stat().st_size != receipt["bytes"] or _sha(path) != receipt["sha256"]):
        raise ValueError("Archive checksum or manifest mismatch")
    _space(receipt["database_bytes"], shutil.disk_usage(root).free, drill=True)
    with _scratch(root) as folder:
        args = ["-h", folder, "-p", str(PORT), "-U", "cs2_loader", "-w"]
        _run([BIN / "createdb", *args, "cs2_drill"], 40)
        _run([BIN / "pg_restore", *args, "--exit-on-error", "--no-owner", "--no-acl",
              "-d", "cs2_drill", path], 3600)
        with _connect(folder, PORT, "cs2_drill") as db:
            restored = _manifest(db)
            for key in ("tables", "latest", "receipts"):
                if restored[key] != receipt[key]:
                    raise ValueError("Restore verification mismatch")
            # Exercise one recovered serving view with the restored catalog.
            if not db.execute("SELECT 1 FROM marts.market_prices LIMIT 1").fetchone():
                raise ValueError("Restored serving view empty")
    return dict(verified=_time(), sha256=receipt["sha256"], tables=len(restored["tables"]),
                rows=sum(restored["tables"].values()), elapsed=round(monotonic()-start, 2))


def execute(root, action):
    import fcntl
    import pwd
    if pwd.getpwuid(os.geteuid()).pw_name != "cs2_loader" or root != ROOT:
        raise PermissionError("Requires the existing host loader")
    with (root / ".recovery.lock").open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        status = root / "backup.json"
        report = _read(status)
        report.update(action=action, started=_time(), state="running", error=None)
        _write(status, report)
        try:
            if action == "backup":
                report["backup"] = backup(root, report.get("backup", {}))
            elif action == "drill":
                report["drill"] = drill(root, report["backup"])
            else:
                raise ValueError("Unknown recovery mode")
            report.update(state="ok", checked=_time())
        except Exception as exc:
            report.update(state="error", checked=_time(), error=type(exc).__name__)
            raise
        finally:
            _write(status, report)
        print(action, "PASS", report[action]["elapsed"], "seconds", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("backup", "drill"))
    execute(ROOT, parser.parse_args().action)
