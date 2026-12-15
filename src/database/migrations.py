"""Idempotent versioned SQLite schema migrations."""

from __future__ import annotations

import sqlite3

from src.database.schema import DDL_STATEMENTS, SCHEMA_VERSION
from src.utils.atomic import utc_now_iso


def get_schema_version(conn: sqlite3.Connection) -> int:
    try:
        row = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
        return int(row[0]) if row and row[0] is not None else 0
    except sqlite3.OperationalError:
        return 0


def apply_migrations(conn: sqlite3.Connection) -> int:
    """Create tables, indexes, and FTS5 index if not already applied."""
    conn.execute("PRAGMA foreign_keys = ON;")
    current = get_schema_version(conn)
    if current >= SCHEMA_VERSION:
        return current

    with conn:
        for ddl in DDL_STATEMENTS:
            conn.execute(ddl)
        conn.execute(
            """
            INSERT OR IGNORE INTO schema_migrations(version, description, applied_at)
            VALUES (?, ?, ?)
            """,
            (SCHEMA_VERSION, "Initial NOVANEX IC DATA ENGINE canonical schema with FTS5", utc_now_iso()),
        )
    return SCHEMA_VERSION
