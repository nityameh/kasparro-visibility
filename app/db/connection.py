"""SQLite connection and transaction helpers.

Design notes
- One connection per thread (the background worker opens its own).
- isolation_level=None puts the driver in autocommit mode so transaction boundaries
  are explicit and visible in our code rather than implied by the driver.
- WAL lets readers proceed while one writer writes. synchronous=FULL trades a little
  speed for durability: a committed approval or decision survives power loss, not
  only a process crash. Throughput is irrelevant at this scale.
- Write transactions use BEGIN IMMEDIATE: the write lock is taken up front, so
  contending writers wait (busy_timeout) instead of failing at COMMIT time.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

BUSY_TIMEOUT_MS = 5000


def connect(path: str | Path) -> sqlite3.Connection:
    path = str(path)
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
    if path != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = FULL")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection, *, write: bool = True) -> Iterator[sqlite3.Connection]:
    """Run a block atomically. Commits on success, rolls back on any exception.

    Do not nest, and do not make external calls (e.g. to a model) inside: the write
    lock would be held for the duration of the call.
    """
    if conn.in_transaction:
        raise RuntimeError("nested transaction: commit/rollback the outer one first")
    conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")
