"""Small persistent watchlist for one private dashboard, separate from price data."""

from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import re
import secrets
import sqlite3


MAX_RULES = 100
_SCHEMA = """
CREATE TABLE IF NOT EXISTS favorites (
    item TEXT PRIMARY KEY NOT NULL COLLATE BINARY,
    window TEXT NOT NULL CHECK(window IN ('6h','24h')),
    direction TEXT NOT NULL CHECK(direction IN ('up','down','both')),
    threshold INTEGER NOT NULL CHECK(threshold BETWEEN 1 AND 100),
    cooldown INTEGER NOT NULL CHECK(cooldown BETWEEN 1 AND 168),
    enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
    revision TEXT NOT NULL UNIQUE,
    updated_at TEXT NOT NULL
)"""


def _path(root):
    return root / "preferences" / "favorites.sqlite3"


def _validate_item(item):
    # Preserve the exact market spelling and Unicode. The caller checks catalog membership.
    if (not isinstance(item, str) or not 1 <= len(item) <= 300 or item != item.strip()
            or re.search(r"[\x00-\x1f\x7f]", item)):
        raise ValueError("Invalid favorite item")
    item.encode("utf-8")


def _validate_rule(window, direction, threshold, cooldown, enabled):
    if (window not in ("6h", "24h") or direction not in ("up", "down", "both")
            or type(threshold) is not int or not 1 <= threshold <= 100
            or type(cooldown) is not int or not 1 <= cooldown <= 168
            or type(enabled) is not bool):
        raise ValueError("Invalid favorite rule")


def _revision(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value) is not None


def _unpack(row):
    rule = dict(row)
    if (rule["enabled"] not in (0, 1) or not _revision(rule["revision"])
            or not isinstance(rule["updated_at"], str)
            or datetime.fromisoformat(rule["updated_at"]).utcoffset() != timedelta(0)):
        raise ValueError("Invalid stored rule state")
    rule["enabled"] = bool(rule["enabled"])
    _validate_item(rule["item"])
    _validate_rule(rule["window"], rule["direction"], rule["threshold"], rule["cooldown"], rule["enabled"])
    return rule


def list_rules(root):
    """Return a fresh, bounded read-only snapshot without initializing the store."""
    path = _path(root)
    try:
        path.stat()
    except FileNotFoundError:
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("SELECT * FROM favorites ORDER BY item LIMIT ?", (MAX_RULES + 1,)).fetchall()
        if len(rows) > MAX_RULES:
            raise ValueError("Too many stored favorites")
        return [_unpack(row) for row in rows]


@contextmanager
def _edit(root, item, expected):
    _validate_item(item)
    path = _path(root)
    if expected is None:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    elif not _revision(expected) or not path.is_file():
        raise ValueError("Invalid revision or missing favorite")
    with closing(sqlite3.connect(path, timeout=2)) as db, db:
        db.row_factory = sqlite3.Row
        # Serialize the revision check and the capacity check with the write.
        db.execute("BEGIN IMMEDIATE")
        db.execute(_SCHEMA)
        current = db.execute("SELECT * FROM favorites WHERE item=?", (item,)).fetchone()
        if (current["revision"] if current else None) != expected:
            raise ValueError("Favorite changed. Refresh before editing.")
        yield db, _unpack(current) if current else None


def save_rule(root, item, *, window="24h", direction="both", threshold=10, cooldown=24,
              enabled=True, expected=None):
    """Create a favorite or edit only the revision displayed in the caller's tab."""
    _validate_rule(window, direction, threshold, cooldown, enabled)
    settings = dict(window=window, direction=direction, threshold=threshold,
                    cooldown=cooldown, enabled=enabled)
    with _edit(root, item, expected) as (db, current):
        if current:
            if all(current[key] == value for key, value in settings.items()):
                return current
        elif db.execute("SELECT count(*) FROM favorites").fetchone()[0] >= MAX_RULES:
            raise ValueError("Favorite limit reached")
        rule = dict(item=item, **settings, revision=secrets.token_hex(16),
                    updated_at=datetime.now(timezone.utc).isoformat())
        db.execute("""INSERT INTO favorites
                      (item, window, direction, threshold, cooldown, enabled, revision, updated_at)
                      VALUES (:item, :window, :direction, :threshold, :cooldown, :enabled, :revision, :updated_at)
                      ON CONFLICT(item) DO UPDATE SET
                      window=excluded.window, direction=excluded.direction, threshold=excluded.threshold,
                      cooldown=excluded.cooldown, enabled=excluded.enabled,
                      revision=excluded.revision, updated_at=excluded.updated_at""", rule)
        return rule


def remove_rule(root, item, expected):
    """Forget one matching rule. Previously recorded alerts stay independent."""
    if expected is None:
        raise ValueError("Expected a favorite revision")
    with _edit(root, item, expected) as (db, _):
        db.execute("DELETE FROM favorites WHERE item=? AND revision=?", (item, expected))
