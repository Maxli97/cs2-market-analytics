"""Shared, local project budget. The caller verifies the promotional grant.

Use a dedicated persistent SQLite file for all sessions on the host. Amounts
are integer micro-USD. An unconfirmed request keeps its full reservation.
"""

from contextlib import closing, contextmanager
from datetime import datetime
import os
import secrets
import sqlite3
import time


class BudgetUnavailable(RuntimeError):
    """Fall back to local evidence without issuing another model request."""


def _seconds(value):
    if type(value) is int and 0 <= value < 2**63:
        return value
    try:
        if isinstance(value, str):
            value = datetime.fromisoformat(value)
        if isinstance(value, datetime) and value.utcoffset() is not None and not value.microsecond:
            return _seconds(int(value.timestamp()))
    except (ValueError, OverflowError, OSError) as exc:
        raise BudgetUnavailable("Invalid grant time") from exc
    raise BudgetUnavailable("An absolute grant time in whole seconds is required")


def _amount(value, minimum=1):
    if type(value) is not int or not minimum <= value < 2**63:
        raise BudgetUnavailable("Invalid micro-USD amount")
    return value


class Budget:
    """One explicit [start, end) grant. No calendar reset or carry forward."""

    def __init__(self, path, start, end, allocation_microusd):
        if not isinstance(path, (str, os.PathLike)) or os.fspath(path) in ("", ":memory:"):
            raise BudgetUnavailable("Persistent ledger required")
        self.path = os.path.abspath(path)
        self.start, self.end = _seconds(start), _seconds(end)
        if self.start >= self.end:
            raise BudgetUnavailable("Invalid grant interval")
        self.allocation = _amount(allocation_microusd)
        self.limit = self.allocation * 9 // 10

    @contextmanager
    def _ledger(self, *, charging=True):
        try:
            with closing(sqlite3.connect(self.path, timeout=3)) as db, db:
                # Serialize the balance check and reservation before any network I/O.
                db.execute("BEGIN IMMEDIATE")
                if charging and not self.start <= time.time() < self.end:
                    raise BudgetUnavailable("No active grant")
                if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone():
                    db.execute("""CREATE TABLE grants (
                        start INTEGER PRIMARY KEY, end INTEGER NOT NULL, allocation INTEGER NOT NULL)""")
                    db.execute("""CREATE TABLE holds (
                        id TEXT PRIMARY KEY, start INTEGER NOT NULL, reserved INTEGER NOT NULL,
                        actual INTEGER, CHECK(reserved > 0), CHECK(actual >= 0))""")
                    db.execute("CREATE INDEX holds_by_start ON holds(start)")
                # A changed amount or shifted boundary must never reset a current grant.
                overlapping = db.execute("SELECT start,end,allocation FROM grants WHERE start<? AND end>?",
                                         (self.end, self.start)).fetchall()
                grant = (self.start, self.end, self.allocation)
                if not overlapping and charging:
                    db.execute("INSERT INTO grants VALUES (?,?,?)", grant)
                elif overlapping != [grant]:
                    raise BudgetUnavailable("Grant differs from the recorded period")
                yield db
        except (sqlite3.Error, OSError, ValueError, OverflowError) as exc:
            raise BudgetUnavailable("Budget ledger unavailable") from exc

    def _available(self, db):
        spent, overrun = db.execute("""SELECT coalesce(sum(coalesce(actual,reserved)),0),
            max(actual > reserved) FROM holds WHERE start=?""", (self.start,)).fetchone()
        return 0 if overrun else max(0, self.limit - spent)

    def remaining(self):
        """Spendable micro-USD after reservations and the protected 10%."""
        with self._ledger() as db:
            return self._available(db)

    def reserve(self, max_cost_microusd):
        cost = _amount(max_cost_microusd)
        with self._ledger() as db:
            if cost > self._available(db):
                raise BudgetUnavailable("Project spending limit reached")
            hold = secrets.token_hex(16)
            db.execute("INSERT INTO holds(id,start,reserved) VALUES (?,?,?)", (hold, self.start, cost))
        return hold

    def settle(self, hold_id, actual_microusd):
        """Finalize once. Late replies charge the original period, even after expiry."""
        cost = _amount(actual_microusd, minimum=0)
        with self._ledger(charging=False) as db:
            row = db.execute("SELECT reserved,actual FROM holds WHERE id=? AND start=?",
                             (hold_id, self.start)).fetchone()
            if not row or row[1] not in (None, cost):
                raise BudgetUnavailable("Missing or conflicting reservation")
            if row[1] is None:
                db.execute("UPDATE holds SET actual=? WHERE id=?", (cost, hold_id))
        # Persist the overrun before surfacing it. Block new calls for this grant.
        if cost > row[0]:
            raise BudgetUnavailable("Actual usage exceeded reservation")
