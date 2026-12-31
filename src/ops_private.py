"""Local backup of the risk journal, optional favorites and operator billing.

Each SQLite database gets its own online snapshot. A matching latest report and
its referenced feed receipts are included when available. This is not an atomic
snapshot across unrelated services, an off-volume copy or a live restore.
Only the two named V4.2 archives rotate. Credentials, grants, AI ledgers and
unreferenced feed files are outside the allowlist.
"""
import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
from tempfile import NamedTemporaryFile, TemporaryDirectory
from time import monotonic
from zipfile import ZIP_DEFLATED, ZipFile


RESERVE = 20 * 1024**3
MARKER = b"cs2-private-backup-v1"
JOURNAL = "risk-journal.sqlite3"
PREFS = "preferences/favorites.sqlite3"
TABLES = {JOURNAL: ("signals", "gates", "checks", "latest"), PREFS: ("favorites",)}
LIMIT = 4_000_000
EMPTY = dict(last_success=None, files=0, bytes=0, sqlite=0, receipts=0, favorites=False,
             billing=False, slot=None, sha256=None)


class _Failure(Exception):
    """Only controlled reason codes reach the status file."""


def _guard(path, required=0):
    if shutil.disk_usage(path).free < RESERVE + required:
        raise _Failure("low_disk")


def _present(path):
    if path.is_symlink():
        raise _Failure("unsafe_path")
    if not path.exists():
        return False
    if not path.is_file() or path.stat().st_nlink != 1:
        raise _Failure("unsafe_path")
    return True


def _digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


@contextmanager
def _exclusive(root):
    """Avoid overlapping a Linux timer and an operator run. No stale lock file."""
    if os.name != "posix":
        yield
        return
    import fcntl
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def _source(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=3))


def _counts(db, name):
    return {table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for table in TABLES[name]}


def _snapshot(source, destination, name):
    deadline = monotonic() + 90

    def progress(status, remaining, total):
        if monotonic() > deadline:
            raise _Failure("busy")
        _guard(destination.parent, 4 * 1024**2)

    destination.parent.mkdir(exist_ok=True)
    with _source(source) as db, closing(sqlite3.connect(destination)) as target:
        db.execute("BEGIN")
        counts = _counts(db, name)
        size = db.execute("PRAGMA page_count").fetchone()[0] * db.execute("PRAGMA page_size").fetchone()[0]
        _guard(destination.parent, size * 3 + 16 * 1024**2)
        db.backup(target, pages=256, progress=progress, sleep=0.05)
        return counts


def _collect(folder, root, risk):
    if risk.is_symlink() or (risk / "preferences").is_symlink():
        raise _Failure("unsafe_path")
    if not _present(risk / JOURNAL):
        raise _Failure("missing_journal")
    counts = {}
    for name in TABLES:
        if _present(risk / name):
            counts[name] = _snapshot(risk / name, folder / name, name)
    if JOURNAL not in counts:
        raise _Failure("missing_journal")
    names = list(counts)
    for source in (root / "billing.json", risk / "latest.json"):
        if not _present(source):
            continue
        with source.open("rb") as f:
            raw = f.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise _Failure("oversize")
        report = json.loads(raw)
        if report["version"] != 1:
            raise _Failure("invalid_report")
        (folder / source.name).write_bytes(raw)
        names.append(source.name)
        if source.name == "billing.json":
            if not isinstance(report["snapshots"], list):
                raise _Failure("invalid_report")
            continue
        with _source(folder / JOURNAL) as journal:
            checked = journal.execute("SELECT checked FROM latest WHERE slot=1").fetchone()
        if not checked or datetime.fromisoformat(checked[0]) != datetime.fromisoformat(report["checked"]):
            raise _Failure("report_mismatch")
        receipts = {receipt["sha256"] for section in ("news", "calendar")
                    for receipt in report[section]["receipts"]}
        if len(receipts) > 6:
            raise _Failure("invalid_report")
        for digest in sorted(receipts):
            if not re.fullmatch("[0-9a-f]{64}", digest):
                raise _Failure("invalid_receipt")
            name = digest + ".gz"
            if not _present(risk / name) or (risk / name).stat().st_size > LIMIT:
                raise _Failure("missing_receipt")
            shutil.copyfile(risk / name, folder / name)
            with gzip.open(folder / name, "rb") as f:
                body = f.read(LIMIT + 1)
            if len(body) > LIMIT or hashlib.sha256(body).hexdigest() != digest:
                raise _Failure("invalid_receipt")
            names.append(name)
    return dict(counts=counts, hashes={n: _digest(folder / n) for n in names})


def _drill(folder, archive, manifest):
    """Restore only expected members into a fresh directory. Verify bytes and rows."""
    with TemporaryDirectory(dir=folder) as tmp, ZipFile(archive) as z:
        if json.loads(z.read("manifest.json")) != manifest:
            raise _Failure("manifest")
        for name, expected in manifest["hashes"].items():
            copy = Path(tmp) / name
            copy.parent.mkdir(exist_ok=True)
            with z.open(name) as src, copy.open("xb") as dst:
                shutil.copyfileobj(src, dst)
            if _digest(copy) != expected:
                raise _Failure("checksum")
            if name in TABLES:
                with _source(copy) as db:
                    if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                        raise _Failure("integrity")
                    if _counts(db, name) != manifest["counts"][name]:
                        raise _Failure("counts")


def _run(root, risk, now, previous):
    private = root / "private"
    if private.is_symlink():
        raise _Failure("unsafe_path")
    private.mkdir(mode=0o700, exist_ok=True)
    if previous.get("last_success"):
        last = datetime.fromisoformat(previous["last_success"])
        if now < last or previous["slot"] not in ("a", "b"):
            raise _Failure("invalid_time")
        if now.date() == last.date():
            archive = private / (previous["slot"] + ".zip")
            if not _present(archive) or _digest(archive) != previous["sha256"]:
                raise _Failure("checksum")
            return {k: previous[k] for k in EMPTY}
    slot = "b" if previous["slot"] == "a" else "a"
    target = private / (slot + ".zip")
    if _present(target):
        with ZipFile(target) as old:
            if old.comment != MARKER or previous["slot"] is None:
                raise _Failure("slot_conflict")
            expected = json.loads(old.read("manifest.json"))["hashes"]
            if sorted(old.namelist()) != sorted([*expected, "manifest.json"]):
                raise _Failure("slot_conflict")
    _guard(private, 128 * 1024**2)
    with TemporaryDirectory(dir=private) as tmp:
        stage = Path(tmp)
        manifest = _collect(stage, root, risk)
        manifest["checked"] = now.isoformat()
        hashes = manifest["hashes"]
        _guard(private, 2 * sum((stage / name).stat().st_size for name in hashes) + 1024**2)
        archive = stage / "snapshot.zip"
        with ZipFile(archive, "x", compression=ZIP_DEFLATED, compresslevel=1) as z:
            z.comment = MARKER
            z.writestr("manifest.json", json.dumps(manifest))
            for name in hashes:
                z.write(stage / name, name)
        _drill(private, archive, manifest)
        _guard(private)
        archive.chmod(0o600)
        with archive.open("r+b") as f:
            os.fsync(f.fileno())
        record = dict(last_success=now.isoformat(), files=len(hashes), bytes=archive.stat().st_size,
                      sqlite=len(manifest["counts"]), receipts=sum(n.endswith(".gz") for n in hashes),
                      favorites=PREFS in hashes, billing="billing.json" in hashes,
                      slot=slot, sha256=_digest(archive))
        os.replace(archive, target)
        return record


def backup(root, risk_root, now):
    """Run once per UTC date in a serialized service, with same-day hash rechecks."""
    if now.utcoffset() is None:
        raise ValueError("Expected an aware timestamp")
    now = now.astimezone(timezone.utc)
    root, risk_root = Path(root), Path(risk_root)
    if root.is_symlink() or root.resolve() == risk_root.resolve():
        raise ValueError("Separate, private operations root required")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with _exclusive(root):
        return _publish(root, risk_root, now)


def _publish(root, risk_root, now):
    status = root / "private-status.json"
    previous = EMPTY
    if _present(status):
        document = json.loads(status.read_bytes())
        if document.get("version") != 1:
            raise ValueError("Unknown private backup status")
        previous = {k: document[k] for k in EMPTY}
    try:
        record = _run(root, risk_root, now, previous)
        failure = None
    except _Failure as exc:
        record, failure = previous, str(exc)
    except Exception:
        record, failure = previous, "backup_failed"
    report = dict(**record, version=1, checked=now.isoformat(),
                  state="error" if failure else "ok", error=failure)
    with NamedTemporaryFile(dir=root, delete=False) as f:
        f.write(json.dumps(report, allow_nan=False).encode())
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, status)
    return report


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--root", type=Path, required=True)
    cli.add_argument("--risk-root", type=Path, required=True)
    args = cli.parse_args()
    result = backup(args.root, args.risk_root, datetime.now(timezone.utc))
    print(result["state"], result["last_success"], result["error"])
    raise SystemExit(int(result["state"] != "ok"))
