"""Forward-only SQL migrations.

Files named NNN_name.sql in app/db/migrations are applied once, in order. Each file
runs inside a single transaction together with its schema_migrations bookkeeping row,
so a failing migration leaves no partial schema behind (SQLite DDL is transactional).

Limit: init is meant to run once at process start. Two processes initialising a fresh
database at the same instant is not coordinated beyond SQLite's own locking.
"""
from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .connection import connect

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_NAME = re.compile(r"^(\d{3})_[a-z0-9_]+\.sql$")


class MigrationError(RuntimeError):
    pass


def _discover(directory: Path) -> list[tuple[str, Path]]:
    found = []
    for p in sorted(directory.glob("*.sql")):
        if not _NAME.match(p.name):
            raise MigrationError(f"bad migration filename: {p.name} (expected NNN_name.sql)")
        found.append((p.name, p))
    return found


def init_db(conn: sqlite3.Connection, migrations_dir: Path = MIGRATIONS_DIR) -> list[str]:
    """Apply any unapplied migrations. Safe to call repeatedly. Returns names applied now."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        " name TEXT PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    applied = {r["name"] for r in conn.execute("SELECT name FROM schema_migrations")}
    newly = []
    for name, path in _discover(migrations_dir):
        if name in applied:
            continue
        sql = path.read_text(encoding="utf-8")
        stamp = datetime.now(timezone.utc).isoformat()
        script = (
            "BEGIN IMMEDIATE;\n"
            f"{sql}\n"
            f"INSERT INTO schema_migrations(name, applied_at) VALUES ('{name}', '{stamp}');\n"
            "COMMIT;"
        )
        try:
            conn.executescript(script)
        except sqlite3.Error as exc:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise MigrationError(f"migration {name} failed and was rolled back: {exc}") from exc
        newly.append(name)
    return newly


def open_db(path: str | Path) -> sqlite3.Connection:
    """Connect and make sure the schema is up to date."""
    conn = connect(path)
    init_db(conn)
    return conn
