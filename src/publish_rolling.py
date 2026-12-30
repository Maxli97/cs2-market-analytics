"""Verify and publish both 30-day daily windows in one PostgreSQL transaction."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal, localcontext
import hashlib

from src.audit_hourly_daily import _day
from src.openskin_bulk import MARKETS
from src.openskin_history import request_id
from src.rolling_daily import KINDS, encode, fetch_start, requests_for


_SEED = {
    "hourly": """SELECT market_hash_name,market_code,samples,-run_id AS seed_run,
                 page AS seed_page,'{}'::jsonb AS refs
                 FROM provider.candle_series WHERE run_id=%s""",
    "daily": """SELECT market_hash_name,market_code,samples,-run_id AS seed_run,
                ordinal AS seed_page,'{}'::jsonb AS refs
                FROM provider.series WHERE run_id=%s""",
}
_CURRENT = """SELECT market_hash_name,market_code,samples,seed_run,seed_page,refs
              FROM provider.roll_series WHERE run_id=%s AND kind=%s"""

# Remove expired keys from both maps. Only incoming days that actually replace
# a point get a new source reference. A missing/nonpositive refresh cannot
# overwrite a prior positive value, even when a later date is available.
_MERGE = """
WITH previous AS ({previous}), incoming AS MATERIALIZED (
    SELECT b.run_id,b.page,b.market_code,b.kind,j.key COLLATE "C" AS market_hash_name,
           j.value AS changes
    FROM provider.roll_batch b CROSS JOIN LATERAL jsonb_each(b.payload) j
    WHERE b.run_id=%s AND b.kind=%s
)
INSERT INTO provider.roll_series
   (run_id,page,market_code,kind,market_hash_name,samples,seed_run,seed_page,refs)
SELECT i.run_id,i.page,i.market_code,i.kind,i.market_hash_name,
       (coalesce(o.samples,'{{}}'::jsonb) - %s::text[]) || merged.samples,
       o.seed_run,o.seed_page,(coalesce(o.refs,'{{}}'::jsonb) - %s::text[]) || merged.refs
FROM incoming i
LEFT JOIN previous o USING (market_hash_name,market_code)
CROSS JOIN LATERAL (
    SELECT coalesce(jsonb_object_agg(d.key,d.value),'{{}}'::jsonb) AS samples,
           coalesce(jsonb_object_agg(d.key,jsonb_build_array(i.run_id,i.page)),'{{}}'::jsonb) AS refs
    FROM jsonb_each(i.changes) d
    WHERE coalesce((d.value {price})::numeric,0)>0
       OR coalesce((o.samples->d.key {price})::numeric,0)<=0
) merged
"""


def _validate(payload, kind, dates):
    positive = 0
    with localcontext() as ctx:
        for series in payload.values():
            if not isinstance(series, dict) or not series.keys() <= dates:
                raise ValueError("Unexpected date in rolling payload")
            for sample in series.values():
                if kind == "hourly":
                    _, valid = _day(sample, ctx)
                    positive += valid > 0
                else:
                    if (not isinstance(sample, list) or len(sample) != 3
                            or not isinstance(sample[0], str)
                            or any(v is not None and (type(v) is not int or v < 0) for v in sample[1:])):
                        raise ValueError("Invalid native daily sample")
                    amount = Decimal(sample[0])
                    if not amount.is_finite():
                        raise ValueError("Non-finite native daily price")
                    positive += amount > 0
    return positive


def _verify(db, run_id, first, target, names):
    expected = {(page, req["marketplace"], req["interval"]): req
                for page, req in requests_for(names, first, target)}
    dates = {(first + timedelta(days=i)).isoformat() for i in range((target-first).days + 1)}
    positive = {(market, kind): 0 for market in MARKETS for kind in KINDS}
    with db.cursor(name="verify_rolling") as batches:
        batches.itersize = 2
        batches.execute("""SELECT page,market_code,kind,request_id,daily_sha256,payload
                           FROM provider.roll_batch WHERE run_id=%s""", (run_id,))
        for page, market, kind, identity, digest, payload in batches:
            req = expected.pop((page, market, kind), None)
            if (not req or identity != request_id(req) or not isinstance(payload, dict)
                    or payload.keys() != set(req["items"])
                    or hashlib.sha256(encode(payload).encode("utf-8")).hexdigest() != digest):
                raise ValueError("Unexpected, duplicated or corrupt rolling checkpoint")
            positive[market, kind] += _validate(payload, kind, dates)
    if expected or not all(positive.values()):
        raise ValueError("Incomplete rolling import or empty market history")


def publish(db, run_id):
    """Replace only the current materialization. Keep seed snapshots and checkpoints."""
    if not db.autocommit:
        raise ValueError("Rolling publication requires autocommit")
    with db.transaction():
        if not db.execute("SELECT pg_try_advisory_xact_lock(20261227,2)").fetchone()[0]:
            raise RuntimeError("Another history import is active")
        run = db.execute("""SELECT first_fetch,target,names,completed_at
            FROM provider.roll_run WHERE id=%s FOR UPDATE""", (run_id,)).fetchone()
        if not run or run[3] is not None:
            raise ValueError("Unknown or already published roll")
        first, target, names, _ = run
        previous = db.execute("""SELECT id,target FROM provider.roll_run
            WHERE completed_at IS NOT NULL ORDER BY target DESC LIMIT 1""").fetchone()
        seeds = {}
        if previous:
            latest = previous[1]
        else:
            for kind, table in (("daily", "provider.run"), ("hourly", "provider.candle_run")):
                seeds[kind] = db.execute(f"""SELECT id,last_day FROM {table}
                    WHERE completed_at IS NOT NULL ORDER BY id DESC LIMIT 1""").fetchone()
            latest = max((row[1] for row in seeds.values() if row), default=None)
        if (latest and target <= latest) or (previous and run_id <= previous[0]):
            raise ValueError("Rolling history cannot move backwards")
        start = fetch_start(target, latest, datetime.now(timezone.utc).date())
        if first > start:
            raise ValueError("Rolling checkpoint leaves a gap")
        db.execute("LOCK TABLE provider.roll_batch IN SHARE MODE")
        _verify(db, run_id, first, target, names)
        for kind in KINDS:
            if previous:
                source, params = _CURRENT, (previous[0], kind)
                last = previous[1]
            else:
                seed = seeds[kind]
                source, params = _SEED[kind], (seed[0] if seed else None,)
                last = seed[1] if seed else target
            expired = [(last - timedelta(days=29-i)).isoformat()
                       for i in range(min(30, (target-last).days))]
            sql = _MERGE.format(previous=source, price="->>'close'" if kind == "hourly" else "->>0")
            rows = db.execute(sql, (*params, run_id, kind, expired, expired)).rowcount
            if rows != len(names) * len(MARKETS):
                raise ValueError("Unexpected number of merged series")
        if previous:
            db.execute("DELETE FROM provider.roll_series WHERE run_id=%s", (previous[0],))
        db.execute("UPDATE provider.roll_run SET completed_at=clock_timestamp() WHERE id=%s", (run_id,))
