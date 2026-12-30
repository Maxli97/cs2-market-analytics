"""Run the installed worker in rollback-only transactions against the private database."""
from datetime import timedelta, datetime, timezone
import json

from dashboard.candles import candle_trends, compare_daily
from dashboard.sql_tools import CANDLES, PROVIDER
from src.publish_rolling import publish
from src.rolling_daily import collect


def fixture(req):
    # A late correction, a missing middle date and a new day. The hours are
    # deliberately reversed so the SQL readback also verifies UTC ordering.
    history = {}
    for name in req["items"]:
        rows = [{"timestamp": req["from"] + "T00:00:00Z", "price": 37}]
        if req["interval"] == "hourly":
            rows += [{"timestamp": req["to"] + "T21:00:00Z", "price": 51},
                     {"timestamp": req["to"] + "T01:00:00Z", "price": 46}]
        else:
            rows.append({"timestamp": req["to"] + "T00:00:00Z", "price": 50})
        history[name] = rows
    return json.dumps({**{k: v for k, v in req.items() if k != "items"},
                       "data": history, "count": len(history)}).encode()


def check():
    import psycopg
    from psycopg.rows import dict_row

    names = ["AK-47 | Redline (Field-Tested)", "AWP | Asiimov (Field-Tested)"]
    with psycopg.connect(dbname="cs2", host="/var/run/postgresql", user="cs2_loader",
                         autocommit=True) as db:
        current = db.execute("SELECT max(last_day) FROM marts.candle_daily").fetchone()[0]
        target = current + timedelta(days=1)
        if target >= datetime.now(timezone.utc).date():
            raise RuntimeError("Requires an unprocessed, closed target day")
        first = target - timedelta(days=2)
        with db.transaction(force_rollback=True):
            db.execute("SET LOCAL lock_timeout = '3s'")
            db.execute("SET LOCAL statement_timeout = '60s'")
            rid = db.execute("""INSERT INTO provider.roll_run(target,first_fetch,names)
                              VALUES (%s,%s,%s) RETURNING id""", (target, first, names)).fetchone()[0]
            args = db, rid, first, target, names
            assert collect(*args, transport=fixture, sleep=lambda x: None) == (10, 0)
            assert collect(*args, transport=fixture, sleep=lambda x: None) == (0, 10)
            # The previous publication must stay readable while batches are pending.
            assert db.execute("SELECT max(last_day) FROM marts.candle_daily").fetchone()[0] == current
            publish(db, rid)
            with db.cursor(row_factory=dict_row) as reader:
                candles = reader.execute(CANDLES, (names[0],)).fetchall()
                native = reader.execute(PROVIDER, (names[0],)).fetchall()
            assert len(candles) == len(native) == 5
            points = compare_daily(candle_trends(candles, 30), native)
            assert len(points) == 150
            assert all(p["first_day"] == target - timedelta(days=29)
                       and p["last_day"] == target for p in points)
            latest = [p for p in points if p["price_date"] == target]
            assert len(latest) == 5 and all(p["open"] == 46 and p["close"] == 51
                and p["close_minus_native"] == 1 and p["valid"] == 2
                and p["request_id"] != p["native_request_id"] for p in latest)
            assert all(p["close"] == 37 for p in points if p["price_date"] == first)
            assert any(p["close"] and p["request_id"] != latest[0]["request_id"]
                       for p in points if p["price_date"] == current)
            print("PASS paired 30-day window, corrections, gaps, independent receipts and resume", flush=True)
        assert not db.execute("SELECT 1 FROM provider.roll_run WHERE id=%s", (rid,)).fetchone()
        assert db.execute("SELECT max(last_day) FROM marts.candle_daily").fetchone()[0] == current
        print("PASS rollback, original revision remains visible", flush=True)


if __name__ == "__main__":
    check()
