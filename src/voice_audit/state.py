"""Durable per-borrower call counters, so frequency limits hold across batches and restarts.

Each counted call is stored once with the ordinal it was assigned:
    (lender_id, borrower_id, local_date, call_id) -> ordinal

* Idempotent : re-processing a call returns its stored ordinal; it is never counted twice.
* Late calls : a call arriving in a later batch is numbered after the calls already recorded
               for that day, so it still counts toward the limit; issued verdicts are never rewritten.
* Concurrency: workers only read; the main process writes all new rows in one transaction.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

DayKey = tuple[str, str, str]  # (lender_id, borrower_id, local_date)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS call_ordinals (
    lender_id   TEXT NOT NULL,
    borrower_id TEXT NOT NULL,
    local_date  TEXT NOT NULL,
    call_id     TEXT NOT NULL,
    ordinal     INTEGER NOT NULL,
    PRIMARY KEY (lender_id, borrower_id, local_date, call_id)
)
"""


class FrequencyStore:
    def __init__(self, path: str | Path):
        self.path = str(path)
        with sqlite3.connect(self.path) as conn:
            conn.execute(_SCHEMA)

    def known(self, key: DayKey) -> dict[str, int]:
        """call_id -> ordinal for every call already recorded under this key."""
        with sqlite3.connect(f"file:{self.path}?mode=ro", uri=True) as conn:
            rows = conn.execute(
                "SELECT call_id, ordinal FROM call_ordinals WHERE lender_id=? AND borrower_id=? AND local_date=?",
                key,
            ).fetchall()
        return dict(rows)

    def record(self, rows: list[tuple[str, str, str, str, int]]) -> None:
        with sqlite3.connect(self.path) as conn:
            conn.executemany("INSERT OR IGNORE INTO call_ordinals VALUES (?, ?, ?, ?, ?)", rows)

    def count(self) -> int:
        with sqlite3.connect(self.path) as conn:
            return conn.execute("SELECT COUNT(*) FROM call_ordinals").fetchone()[0]
