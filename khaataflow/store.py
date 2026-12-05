"""SQLite ledger store (prototype). Production target: Cloud SQL for PostgreSQL / AlloyDB.

The ledger is append-only: balances are SUM(amount_paise). Undo and supervisor
reversals add compensating entries; nothing is ever updated or deleted.
Money is stored as integer paise.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from decimal import Decimal

SCHEMA = """
CREATE TABLE IF NOT EXISTS deliveries(
  delivery_id TEXT PRIMARY KEY, invoice_no TEXT UNIQUE, retailer_id TEXT, created_at TEXT,
  intra INTEGER, lines_json TEXT, total_paise INTEGER, status TEXT);
CREATE TABLE IF NOT EXISTS ledger(
  entry_id INTEGER PRIMARY KEY AUTOINCREMENT, retailer_id TEXT, kind TEXT, amount_paise INTEGER,
  ref TEXT, created_at TEXT, actor TEXT, reverses INTEGER, meta_json TEXT);
CREATE TABLE IF NOT EXISTS claims(
  claim_id TEXT PRIMARY KEY, delivery_id TEXT, retailer_id TEXT, created_at TEXT,
  lines_json TEXT, total_paise INTEGER, status TEXT, entry_id INTEGER);
CREATE TABLE IF NOT EXISTS proposals(
  proposal_id TEXT PRIMARY KEY, kind TEXT, actor TEXT, payload_json TEXT, status TEXT,
  created_at TEXT, result_json TEXT);
CREATE TABLE IF NOT EXISTS approvals(
  approval_id TEXT PRIMARY KEY, proposal_id TEXT, reasons_json TEXT, summary TEXT, status TEXT,
  created_at TEXT, decided_by TEXT, decided_at TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, actor TEXT, tool TEXT, args_json TEXT, status TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS one_reversal ON ledger(reverses) WHERE reverses IS NOT NULL;
"""


def paise(x: Decimal) -> int:
    return int((x * 100).to_integral_value())


def rupees(p: int) -> Decimal:
    return (Decimal(p) / 100).quantize(Decimal("0.01"))


def inr(x: Decimal | int) -> str:
    """Indian digit grouping: 1234567.5 -> 12,34,567.50"""
    d = Decimal(x).quantize(Decimal("0.01"))
    neg = d < 0
    s = f"{abs(d):.2f}"
    whole, frac = s.split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        whole = ",".join(parts + [tail])
    return f"{'-' if neg else ''}₹{whole}.{frac}"


class Store:
    def __init__(self, path: str = ":memory:"):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def q(self, sql: str, *args):
        return self.db.execute(sql, args).fetchall()

    def one(self, sql: str, *args):
        r = self.db.execute(sql, args).fetchone()
        return r

    def run(self, sql: str, *args) -> int:
        cur = self.db.execute(sql, args)
        self.db.commit()
        return cur.lastrowid

    def balance(self, retailer_id: str) -> Decimal:
        r = self.one("SELECT COALESCE(SUM(amount_paise),0) s FROM ledger WHERE retailer_id=?", retailer_id)
        return rupees(r["s"])

    def add_entry(self, retailer_id, kind, amount: Decimal, ref, now: datetime, actor, reverses=None, meta=None) -> int:
        return self.run(
            "INSERT INTO ledger(retailer_id,kind,amount_paise,ref,created_at,actor,reverses,meta_json) VALUES(?,?,?,?,?,?,?,?)",
            retailer_id, kind, paise(amount), ref, now.isoformat(), actor, reverses, json.dumps(meta or {}),
        )
