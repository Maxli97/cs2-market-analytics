"""Private V4.1 signal history. One local writer, bounded read-only UI queries."""
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
import sqlite3
import zlib

from dashboard.favorite_prices import scan_favorites
from dashboard.favorites import list_rules


DB = "risk-journal.sqlite3"
PAGE_SIZE = 40
_SCHEMA = """
CREATE TABLE IF NOT EXISTS signals (
 id INTEGER PRIMARY KEY, series TEXT NOT NULL, endpoint TEXT NOT NULL,
 detected TEXT NOT NULL, kind TEXT NOT NULL, item TEXT NOT NULL,
 window TEXT NOT NULL, direction TEXT NOT NULL, markets INTEGER NOT NULL,
 peak REAL NOT NULL, evidence BLOB NOT NULL, UNIQUE(series, endpoint));
CREATE INDEX IF NOT EXISTS signals_day ON signals(detected);
CREATE INDEX IF NOT EXISTS signals_item ON signals(item,detected);
CREATE TABLE IF NOT EXISTS gates (
 series TEXT PRIMARY KEY, seen TEXT NOT NULL, fired TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS checks (
 hour TEXT PRIMARY KEY, checked TEXT NOT NULL, supported INTEGER NOT NULL,
 prices INTEGER NOT NULL, personal INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS latest (
 slot INTEGER PRIMARY KEY CHECK(slot=1), checked TEXT NOT NULL, payload BLOB NOT NULL);
"""


def _pack(data):
    return zlib.compress(json.dumps(data, ensure_ascii=False, allow_nan=False,
                                    separators=(",", ":")).encode("utf-8"))


def _unpack(data):
    return json.loads(zlib.decompress(data))


def _read(root):
    path = (root / DB).resolve().as_uri() + "?mode=ro"
    db = sqlite3.connect(path, uri=True, timeout=2)
    db.row_factory = sqlite3.Row
    return closing(db)


def _stamp(now):
    if now.utcoffset() is None:
        raise ValueError("An aware timestamp is required")
    return now.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _groups(rows, rules=None):
    grouped = defaultdict(list)
    for row in rows:
        if row.get("status", "ok") != "ok":
            continue
        name, window = row["item"], row["window"]
        delta = Decimal(row["current"]) - Decimal(row["previous"])
        if not delta:
            continue
        direction = "up" if delta > 0 else "down"
        if rules is not None:
            rule = rules[name]
            if (not rule["enabled"] or rule["window"] != window
                    or rule["direction"] not in ("both", direction)
                    or abs(delta) * 100 < Decimal(row["previous"]) * rule["threshold"]):
                continue
        endpoint = row["at"] if window == "1d" else _stamp(datetime.fromisoformat(row["at"]))
        grouped[name, window, direction, endpoint].append(row)
    for (name, window, direction, endpoint), group in sorted(grouped.items()):
        rule = rules[name] if rules is not None else None
        yield dict(kind="watch" if rule else "market", item=name, window=window,
                   direction=direction, endpoint=endpoint, rule=rule,
                   rows=sorted(group, key=lambda r: (-abs(r["change_pct"]), r["market"])))


def _events(doc, now, phase):
    for source in ("news", "calendar"):
        if doc[source]["status"] != "ok":
            continue
        for e in doc[source]["events"]:
            stage = phase(e, now)
            if stage in ("recent", "week", "tomorrow", "live"):
                yield dict(kind=source, item="", window=stage, direction="", event=e,
                           endpoint=e["at"], rows=[], rule=None)


def _record(db, entry, now):
    """Keep first-trigger evidence. Suppressed observations never move the cooldown."""
    rule = entry["rule"]
    key = [entry[k] for k in ("kind", "item", "window", "direction")]
    key += [entry.get("event", {}).get("id"), rule["revision"] if rule else None]
    series = json.dumps(key, ensure_ascii=False)
    end = entry["endpoint"]
    prior = db.execute("SELECT seen,fired FROM gates WHERE series=?", (series,)).fetchone()
    if prior is not None:
        seen, fired = prior
        if end <= seen:
            return "repeat"
        delay = rule["cooldown"] if rule else (6 if entry["window"] == "6h" else 0)
        if now < datetime.fromisoformat(fired) + timedelta(hours=delay):
            db.execute("UPDATE gates SET seen=? WHERE series=?", (end, series))
            return "cooldown"
    rows = entry["rows"]
    stamp = _stamp(now)
    db.execute("INSERT INTO signals(series,endpoint,detected,kind,item,window,direction,markets,peak,evidence)"
               " VALUES(?,?,?,?,?,?,?,?,?,?)",
               (series, end, stamp, *key[:4], len(rows),
                rows[0]["change_pct"] if rows else 0, _pack(entry)))
    db.execute("INSERT OR REPLACE INTO gates VALUES(?,?,?)", (series, end, stamp))
    return "fired"


def publish(root, tools, doc, now, phase):
    """Capture measured signals separately from mutable UI preferences."""
    stamp = _stamp(now)
    rules = {r["item"]: r for r in list_rules(root)}
    selected = [r for r in scan_favorites(tools, list(rules), now)
                if r["window"] == rules[r["item"]]["window"]]
    current = {name: dict(revision=rule["revision"], rows=[], triggers={}) for name, rule in rules.items()}
    for row in selected:
        current[row["item"]]["rows"].append(row)
    healthy = all(r["status"] != "error" for r in selected) and len(selected) == len(rules) * 5
    prices = doc["prices"]
    coverage = sum(r["status"] == "ok" for r in prices["coverage"])
    with closing(sqlite3.connect(root / DB, timeout=2)) as db:
        db.executescript(_SCHEMA)
        with db:
            db.execute("BEGIN IMMEDIATE")
            last = db.execute("SELECT checked FROM latest WHERE slot=1").fetchone()
            if last and stamp < last[0]:
                raise ValueError("Out-of-order risk refresh")
            for event in _events(doc, now, phase):
                _record(db, event, now)
            for group in _groups(prices["alerts"]):
                _record(db, group, now)
            for group in _groups(selected, rules):
                trigger = _record(db, group, now)
                current[group["item"]]["triggers"][group["direction"]] = trigger
            db.execute("INSERT OR REPLACE INTO checks VALUES(?,?,?,?,?)",
                       (stamp[:13], stamp, coverage, len(prices["alerts"]), int(healthy)))
            db.execute("INSERT OR REPLACE INTO latest VALUES(1,?,?)", (stamp, _pack(current)))
    return "ok" if healthy else "partial"


def latest(root):
    with _read(root) as db:
        row = db.execute("SELECT checked,payload FROM latest WHERE slot=1").fetchone()
        if row is None:
            raise ValueError("No history publication")
        return row["checked"], _unpack(row["payload"])


def _bounds(day):
    if type(day) is not date:
        raise ValueError("Expected a UTC calendar day")
    return day.isoformat(), (day + timedelta(days=1)).isoformat()


def digest(root, day):
    """Statistics count grouped detections, not individual quotes or trades."""
    bounds = _bounds(day)
    with _read(root) as db, db:
        db.execute("BEGIN")
        activity = dict(db.execute(
            "SELECT count(*) AS scans,max(checked) AS last,min(supported) AS min_coverage,"
            " min(personal) AS personal FROM checks WHERE checked>=? AND checked<?", bounds).fetchone())
        totals = db.execute(
            "SELECT kind,count(*) AS n,count(DISTINCT item) AS variants,"
            " sum(markets>=2) AS multi,sum(direction='up') AS up,sum(direction='down') AS down"
            " FROM signals WHERE detected>=? AND detected<? GROUP BY kind LIMIT 4", bounds)
        activity["groups"] = {r["kind"]: dict(r) for r in totals}
        activity["leaders"] = [dict(r) for r in db.execute(
            "SELECT item,window,direction,markets,peak,detected FROM signals"
            " WHERE detected>=? AND detected<? AND kind='market'"
            " ORDER BY markets DESC,abs(peak) DESC,id DESC LIMIT 8", bounds)]
    return activity


def history(root, day, kind="all", item=None, page=0):
    if kind not in ("all", "market", "watch", "calendar", "news") or type(page) is not int or not 0 <= page <= 10000:
        raise ValueError("Invalid history filter")
    predicate = "detected>=? AND detected<? AND (?='all' OR kind=?) AND (? IS NULL OR item=?)"
    args = (*_bounds(day), kind, kind, item, item)
    with _read(root) as db, db:
        db.execute("BEGIN")
        count = db.execute("SELECT count(*) FROM signals WHERE " + predicate, args).fetchone()[0]
        rows = db.execute("SELECT id,detected,evidence FROM signals WHERE " + predicate +
                          " ORDER BY detected DESC,id DESC LIMIT ? OFFSET ?",
                          (*args, PAGE_SIZE, PAGE_SIZE * page))
        return count, [dict(_unpack(r["evidence"]), detected=r["detected"], id=r["id"]) for r in rows]
