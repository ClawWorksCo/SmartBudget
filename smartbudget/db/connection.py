"""SQLite database connection and initialization."""
from __future__ import annotations

import sqlite3
from pathlib import Path

from smartbudget.db.schema import DDL, SCHEMA_VERSION


def get_connection(db_path: Path) -> sqlite3.Connection:
    """Open a SQLite connection with WAL mode and foreign keys."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(conn: sqlite3.Connection) -> int:
    """Initialize schema if needed. Returns current schema version."""
    # Check if schema_version table exists
    cursor = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_version'"
    )
    if cursor.fetchone() is None:
        # Fresh database — apply full DDL
        conn.executescript(DDL)
        conn.execute(
            "INSERT INTO schema_version (version) VALUES (?)", (SCHEMA_VERSION,)
        )
        conn.commit()
        return SCHEMA_VERSION

    # Check current version
    row = conn.execute(
        "SELECT MAX(version) as v FROM schema_version"
    ).fetchone()
    current = row["v"] if row else 0

    if current < SCHEMA_VERSION:
        # Future: apply migrations here
        conn.executescript(DDL)
        conn.execute(
            "INSERT INTO schema_version (version) VALUES (?)", (SCHEMA_VERSION,)
        )
        conn.commit()

    return SCHEMA_VERSION
