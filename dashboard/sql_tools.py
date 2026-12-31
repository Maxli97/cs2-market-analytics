"""Allowlisted, parameterized PostgreSQL reads; no arbitrary SQL interface."""

from collections import OrderedDict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import os
from threading import BoundedSemaphore, Lock
from time import monotonic

from dashboard.trends import LOOKBACK_DAYS
from dashboard.year_history import LABEL as ANNUAL_LABEL, LAST as ARCHIVE_END


SEARCH = """SELECT market_hash_name FROM core.dim_item
WHERE market_hash_name ILIKE %s ESCAPE '\\' ORDER BY market_hash_name LIMIT %s"""
MATCH_NAMES = """SELECT market_hash_name FROM core.dim_item
WHERE market_hash_name = ANY(%s::text[]) LIMIT 50"""
LATEST = """SELECT market_hash_name, market_code, ask, bid, bid_state, currency, ask_state, usable_ask,
freshness_status, observed_at, source_updated_at, batch_id, checked_at, eligible_until,
source_freshness_seconds, observation_freshness_seconds, present_in_latest_batch, trusted_receipt
FROM marts.market_prices WHERE market_hash_name = %s ORDER BY market_code LIMIT 5"""
HISTORY = """SELECT b.observed_at, h.source_updated_at, m.market_code,
h.ask, h.currency, h.ask_state, b.batch_id
FROM core.fact_price_history h
JOIN core.dim_item i USING (item_id) JOIN core.dim_market m USING (market_id)
JOIN ops.ingestion_batch b USING (batch_key)
WHERE i.market_hash_name = %s AND b.observed_at >= %s
AND b.status = 'published'
ORDER BY b.observed_at DESC, m.market_code LIMIT %s"""
DAILY = """SELECT price_date,market_code,observed_sample_count,valid_sample_count,
missing_sample_count,invalid_sample_count,mean_observed_ask,min_observed_ask,max_observed_ask,
first_observed_ask,last_observed_ask,first_observed_at,last_observed_at
FROM marts.daily_prices WHERE market_hash_name=%s AND price_date >= %s
ORDER BY price_date DESC,market_code LIMIT 1830"""
TREND_OBSERVATIONS = """SELECT price_date,market_code,observed_sample_count,valid_sample_count,
missing_sample_count,invalid_sample_count,ask_sum,mean_observed_ask,first_observed_at,last_observed_at
FROM marts.daily_prices WHERE market_hash_name=%s AND price_date >= %s AND price_date < %s
ORDER BY price_date DESC,market_code LIMIT 1970"""
PROVIDER = """SELECT market_hash_name,market_code,first_day,last_day,revision,request_id,wire_sha256,
received_at,samples,lineage FROM marts.provider_daily
WHERE market_hash_name=%s ORDER BY market_code LIMIT 5"""
CANDLES = """SELECT market_hash_name,market_code,first_day,last_day,revision,request_id,
wire_sha256,daily_sha256,received_at,samples,lineage FROM marts.candle_daily
WHERE market_hash_name=%s ORDER BY market_code LIMIT 5"""
# One statement prevents an hourly-derived close and its volume cross-check
# from coming from different publications during the daily atomic swap.
DAILY_PAIR = f"""SELECT 'candles' AS series_kind, c.* FROM ({CANDLES}) c
UNION ALL SELECT 'native', market_hash_name,market_code,first_day,last_day,revision,request_id,
wire_sha256,NULL::text,received_at,samples,lineage FROM ({PROVIDER}) p
ORDER BY market_code,series_kind LIMIT 10"""
ANNUAL = """SELECT label,market_hash_name,market_code,kind,first_day,last_day,samples,
request_id,wire_sha256,received_at,daily_sha256,lineage
FROM marts.annual_daily WHERE label=%s AND market_hash_name=%s
ORDER BY market_code,kind,first_day LIMIT 33"""
RETIRED = """SELECT market_hash_name,market_code,kind,first_day,last_day,revision,
request_id,wire_sha256,received_at,daily_sha256,samples
FROM marts.annual_updates WHERE market_hash_name=%s AND last_day BETWEEN %s AND %s
AND first_day<%s AND revision<=%s ORDER BY last_day,market_code,kind LIMIT 3650"""
HEALTH = """SELECT (SELECT count(*) FROM core.dim_item) AS item_count,
(SELECT count(*) FROM ops.ingestion_batch WHERE status = 'published') AS published_batches,
(SELECT max(observed_at) FROM ops.ingestion_batch WHERE status = 'published') AS last_observed_at"""
ROLE_CHECK = """SELECT current_setting('transaction_read_only') = 'on'
AND NOT EXISTS (SELECT 1 FROM ops.ingestion_batch WHERE status='published' AND tested_at IS NULL)
AND NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = current_user
AND (rolsuper OR rolcreatedb OR rolcreaterole))
AND NOT EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE n.nspname IN ('core','marts','ops','staging') AND c.relkind IN ('r','p','v','m')
AND has_table_privilege(current_user, c.oid, 'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'))
AS restricted,
(SELECT batch_id FROM ops.ingestion_batch WHERE status='published' AND tested_at IS NOT NULL
 ORDER BY batch_key DESC LIMIT 1) AS publication"""


# A single dashboard process shares a 40-connection host with Airflow and dbt.
_SLOTS = BoundedSemaphore(4)
_WAIT_SECONDS = 0.25
_CACHE_SECONDS = 30
_MAX_KEYS = 64
_MAX_ROWS = 12_000
_CACHE = OrderedDict()
_CACHE_LOCK = Lock()


def _cache_key(connection, publication, sql, params):
    # Only cache public projections of immutable scalar values. Provider
    # revisions advance separately and latest prices expire at query time.
    if not publication or sql not in (SEARCH, DAILY, HISTORY, TREND_OBSERVATIONS):
        return None
    info = connection.info
    if sql == HISTORY:
        name, cutoff, limit = params
        params = (name, int(cutoff.timestamp()) // _CACHE_SECONDS, limit)
    return (info.host, info.port, info.dbname, info.user, publication, sql, params)


def _cached(key, cutoff):
    if key is None:
        return None
    with _CACHE_LOCK:
        entry = _CACHE.get(key)
        if entry is None:
            return None
        expiry, original_cutoff, rows = entry
        if monotonic() >= expiry or (cutoff is not None and cutoff < original_cutoff):
            del _CACHE[key]
            return None
        _CACHE.move_to_end(key)
    # The query orders newest first, so discarding the expired tail cannot
    # hide a more recent row, even when the result was at its SQL row limit.
    return [row.copy() for row in rows if cutoff is None or row["observed_at"] >= cutoff]


def _remember(key, cutoff, rows):
    if key is None or len(rows) > _MAX_ROWS:
        return
    saved = tuple(row.copy() for row in rows)
    with _CACHE_LOCK:
        _CACHE[key] = (monotonic() + _CACHE_SECONDS, cutoff, saved)
        _CACHE.move_to_end(key)
        size = sum(len(entry[2]) for entry in _CACHE.values())
        while len(_CACHE) > _MAX_KEYS or size > _MAX_ROWS:
            _, evicted = _CACHE.popitem(last=False)
            size -= len(evicted[2])


def _bound(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label} must be an integer between {low} and {high}")
    return value


def exact_amount(value):
    """Keep authoritative monetary output decimal, never round through float."""
    if value is None:
        return "—"
    if not isinstance(value, (Decimal, int, str)) or isinstance(value, bool):
        raise ValueError("Monetary output must be exact decimal data")
    amount = Decimal(str(value))
    if not amount.is_finite():
        raise ValueError("Monetary output must be finite")
    return format(amount, "f")


class ReadOnlyTools:
    """One short-lived restricted transaction per tool invocation."""

    def __init__(self, connector=None, *, access_check=None):
        self.connector = connector
        self.access_check = access_check

    def _query(self, sql, params=()):
        if self.access_check:
            self.access_check()
        if not _SLOTS.acquire(timeout=_WAIT_SECONDS):
            raise TimeoutError("Dashboard query capacity reached")
        try:
            return self._read(sql, params)
        finally:
            _SLOTS.release()

    def _read(self, sql, params):
        if self.connector is None:
            import psycopg
            from psycopg.rows import dict_row
            connection = psycopg.connect(
                host=os.environ.get("PGHOST", "127.0.0.1"),
                port=os.environ.get("PGPORT", "5432"),
                dbname=os.environ.get("PGDATABASE", "cs2"),
                user=os.environ.get("PGUSER", "cs2_reader"),
                password=os.environ.get("PGPASSWORD", ""),
                connect_timeout=5, row_factory=dict_row,
                options="-c default_transaction_read_only=on -c statement_timeout=5000 -c lock_timeout=1000",
            )
        else:
            connection = self.connector()
        with connection:
            if self.connector is None:
                connection.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
            with connection.cursor() as cursor:
                cursor.execute(ROLE_CHECK)
                role = cursor.fetchone()
                if not role or role.get("restricted") is not True:
                    raise PermissionError("Serving requires tested batches and a restricted read-only database role")
                if self.access_check:
                    self.access_check()
                key = None
                if self.connector is None:
                    key = _cache_key(connection, role.get("publication"), sql, params)
                cutoff = params[1] if sql == HISTORY else None
                rows = _cached(key, cutoff)
                if rows is None:
                    cursor.execute(sql, params)
                    rows = cursor.fetchall()
                    _remember(key, cutoff, rows)
                if self.access_check:
                    self.access_check()
                return rows

    def search_items(self, text, limit=25):
        if not isinstance(text, str) or not 2 <= len(text.strip()) <= 150:
            raise ValueError("Search requires 2–150 characters")
        escaped = text.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return self._query(SEARCH, (f"%{escaped}%", _bound(limit, 1, 50, "limit")))

    def match_names(self, names):
        if not isinstance(names, list) or not 1 <= len(names) <= 50:
            raise ValueError("Expected 1–50 catalog names")
        for name in names:
            self._name(name)
        return [row["market_hash_name"] for row in self._query(MATCH_NAMES, (names,))]

    def latest_prices(self, name):
        self._name(name)
        return self._query(LATEST, (name,))

    def price_history(self, name, days=7, limit=1500):
        self._name(name)
        days = _bound(days, 1, 31, "days")
        limit = _bound(limit, 1, 2000, "limit")
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        return self._query(HISTORY, (name, cutoff, limit))

    def hourly_window(self, name, days):
        self._name(name)
        days = _bound(days, 1, 30, "days")
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        # Five markets per slot plus room for a boundary-hour receipt.
        return self._query(HISTORY, (name, cutoff, 3610))

    def daily_prices(self, name, days=31):
        self._name(name)
        days = _bound(days, 1, 366, "days")
        first = datetime.now(timezone.utc).date() - timedelta(days=days - 1)
        return self._query(DAILY, (name, first))

    def provider_daily(self, name):
        self._name(name)
        return self._query(PROVIDER, (name,))

    def candle_daily(self, name):
        self._name(name)
        return self._query(CANDLES, (name,))

    def annual_history(self, name):
        """32 published slices per exact item. Detect an extra slice before stitching."""
        self._name(name)
        return self._query(ANNUAL, (ANNUAL_LABEL, name))

    def annual_updates(self, name, latest):
        """Include corrections to the archive once they leave the newest 30 dates."""
        self._name(name)
        first, last, revision = latest["first_day"], latest["last_day"], latest["revision"]
        if (latest["market_hash_name"] != name or type(first) is not date or type(last) is not date
                or (last-first).days != 29 or type(revision) is not int or revision < 1):
            raise ValueError("Expected one paired rolling publication")
        if first < ARCHIVE_END:
            return []
        return self._query(RETIRED, (name, last-timedelta(days=364), last, first, revision))

    def daily_pair(self, name):
        self._name(name)
        candles, native = [], []
        for record in self._query(DAILY_PAIR, (name, name)):
            row = record.copy()
            kind = row.pop("series_kind")
            if kind == "candles":
                candles.append(row)
            elif kind == "native":
                row.pop("daily_sha256", None)
                native.append(row)
            else:
                raise ValueError("Unknown series")
        return candles, native

    def trend_observations(self, name, days, as_of):
        """Use one shared UTC boundary for the chart and its warm-up data."""
        self._name(name)
        days = _bound(days, 1, 365, "days")
        if type(as_of) is not date or as_of > datetime.now(timezone.utc).date():
            raise ValueError("Expected an exclusive UTC cutoff for completed days")
        first = as_of - timedelta(days=days + LOOKBACK_DAYS)
        return self._query(TREND_OBSERVATIONS, (name, first, as_of))

    def health(self):
        rows = self._query(HEALTH)
        return rows[0] if rows else {}

    @staticmethod
    def _name(name):
        if not isinstance(name, str) or not 1 <= len(name) <= 300:
            raise ValueError("An exact item name is required")
