"""Validated daily archive slices plus the separately published live tail."""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from src.openskin_bulk import MARKETS


LABEL = "daily_20251230_20261229_v1"
FIRST = date(2025, 12, 30)
LAST = date(2026, 12, 29)
DAY = timedelta(days=1)
KINDS = ("hourly", "daily")


def _receipt(row, key):
    refs = row.get("lineage") or {}
    if not isinstance(refs, dict):
        raise ValueError("Invalid lineage")
    if refs:
        ref = refs.get(key)
    else:
        ref = [row.get(k) for k in ("request_id", "wire_sha256", "received_at", "daily_sha256")]
    if (not isinstance(ref, list) or len(ref) != 4 or not all(ref[:3])
            or (row.get("kind") == "hourly" and not ref[3])):
        raise ValueError("No source for dated sample")
    return ref


def _slice(row, start, stop, samples, refs):
    if not isinstance(row.get("samples"), dict):
        raise ValueError("Expected daily sample map")
    for key, value in row["samples"].items():
        day = date.fromisoformat(key)
        if key != day.isoformat() or not row["first_day"] <= day <= row["last_day"]:
            raise ValueError("Price outside its source window")
        if start <= day <= stop:
            if key in samples:
                raise ValueError("Overlapping day")
            samples[key], refs[key] = value, _receipt(row, key)


def archive_index(item, rows):
    """A missing request is different from a valid empty series."""
    result = defaultdict(list)
    for row in rows:
        if (row.get("label") != LABEL or row.get("market_hash_name") != item
                or row.get("market_code") not in MARKETS or row.get("kind") not in KINDS):
            raise ValueError("Unexpected archive identity")
        result[row["market_code"], row["kind"]].append(row)
    if len(rows) != 32 or len(result) != 10:
        raise ValueError("Incomplete annual item")
    for parts in result.values():
        parts.sort(key=lambda r: r["first_day"])
        cursor = FIRST
        for row in parts:
            if (row["first_day"] != cursor or type(row["last_day"]) is not date
                    or row["last_day"] < cursor or row["last_day"] > LAST):
                raise ValueError("Gap or overlap in annual request plan")
            cursor = row["last_day"] + DAY
        if cursor != LAST + DAY:
            raise ValueError("Incomplete annual range")
    return result


def _positive(value, kind):
    return bool(value) and (value["valid"] > 0 if kind == "hourly" else Decimal(value[0]) > 0)


def merge_series(parts, recent=None, updates=()):
    """Prepend only earlier dates. In particular, never revive removed tail values."""
    if recent is None:
        # The last slice stores receipts per date instead of one top-level
        # receipt. Use the dated receipts exclusively for archived values.
        samples, refs = {}, {}
        for row in parts:
            _slice(row, FIRST, LAST, samples, refs)
        return {**parts[0], "first_day": FIRST, "last_day": LAST, "revision": 20261229,
                "samples": samples, "lineage": refs, "archive_label": LABEL, "uncovered_days": 0}
    first, last = recent["first_day"], recent["last_day"]
    if first > last or not 0 <= (last - first).days < 30 or last < LAST - DAY:
        raise ValueError("Invalid current window")
    start = max(FIRST, last - 364 * DAY)
    samples, refs = {}, {}
    for row in parts:
        if row["market_code"] != recent["market_code"] or row["market_hash_name"] != recent["market_hash_name"]:
            raise ValueError("Wrong market or variant")
        _slice(row, start, first-DAY, samples, refs)
    # Reapply verified corrections as dates leave the live 30-day view.
    # Match publish_rolling's rule: a nonpositive response cannot erase a positive.
    kind = parts[0]["kind"]
    covered = set()
    for update in sorted(updates, key=lambda r: r["last_day"]):
        a, b = update["first_day"], update["last_day"]
        if (update["market_hash_name"] != recent["market_hash_name"]
                or update["market_code"] != recent["market_code"] or update["kind"] != kind
                or not 0 <= (b-a).days < 30 or not LAST < b <= last
                or update["revision"] > recent["revision"]):
            raise ValueError("Invalid published daily update")
        covered.update(a + i*DAY for i in range((b-a).days+1))
        changes, origins = {}, {}
        _slice(update, start, first-DAY, changes, origins)
        for key, value in changes.items():
            if _positive(value, kind) or not _positive(samples.get(key), kind):
                samples[key], refs[key] = value, origins[key]
    _slice({**recent, "kind": kind}, first, last, samples, refs)
    gap_start = max(start, LAST+DAY)
    missing = sum(gap_start + i*DAY not in covered for i in range((first-gap_start).days))
    return {**recent, "first_day": start, "samples": samples, "lineage": refs,
            "archive_label": LABEL, "uncovered_days": missing}


def extend_pair(item, archive, candles, native, updates=()):
    """Use the daily_pair snapshot on all overlapping dates for both sources."""
    index = archive_index(item, archive)
    windows = {(row["first_day"], row["last_day"], row["revision"]) for row in (*candles, *native)}
    if len(windows) != 1:
        raise ValueError("Mismatched rolling publications")
    retained = defaultdict(list)
    unique = set()
    for update in updates:
        key = (update["market_code"], update["kind"])
        identity = key + (update["last_day"],)
        if key not in index or identity in unique:
            raise ValueError("Unknown or duplicated checkpoint")
        unique.add(identity)
        retained[key].append(update)
    result = []
    for kind, rows in zip(KINDS, (candles, native)):
        if len(rows) != 5 or {r["market_code"] for r in rows} != set(MARKETS):
            raise ValueError("Incomplete current market coverage")
        result.append([merge_series(index[r["market_code"], kind], r, retained[r["market_code"], kind])
                       for r in rows])
    return tuple(result)


def frozen_pair(item, archive):
    index = archive_index(item, archive)
    return tuple([merge_series(index[m, kind]) for m in MARKETS] for kind in KINDS)
