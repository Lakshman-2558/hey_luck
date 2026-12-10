"""SQLite connection + schema bootstrap for Hey Luck memory.

Why SQLite here:
- Zero server on the user's laptop
- One file under data/ (easy backup)
- Real SQL so we can grow into Postgres later with similar queries
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from backend.core.config import PROJECT_ROOT
from backend.core.logging import get_logger

logger = get_logger(__name__)

DATA_DIR = PROJECT_ROOT / "data"
DB_PATH = DATA_DIR / "hey_luck.db"
SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def get_connection(db_path: Path | None = None) -> sqlite3.Connection:
    """Open a SQLite connection with foreign keys and busy_timeout enabled."""
    path = db_path or DB_PATH
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=5.0, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON;")
    connection.execute("PRAGMA busy_timeout = 5000;")
    return connection


def _get_table_columns(connection: sqlite3.Connection, table_name: str) -> set[str]:
    rows = connection.execute(f"PRAGMA table_info({table_name});").fetchall()
    return {str(row["name"]) for row in rows}


def _migrate_schema(connection: sqlite3.Connection) -> None:
    """Safely migrate pre-existing SQLite tables to add Task 2.1 columns and indexes."""
    session_cols = _get_table_columns(connection, "sessions")
    session_migrations: list[tuple[str, str]] = [
        ("owner_id", "ALTER TABLE sessions ADD COLUMN owner_id TEXT NOT NULL DEFAULT 'local';"),
        ("device_id", "ALTER TABLE sessions ADD COLUMN device_id TEXT;"),
        ("title", "ALTER TABLE sessions ADD COLUMN title TEXT;"),
        ("status", "ALTER TABLE sessions ADD COLUMN status TEXT NOT NULL DEFAULT 'active';"),
        ("last_activity_at", "ALTER TABLE sessions ADD COLUMN last_activity_at TEXT;"),
        ("context_json", "ALTER TABLE sessions ADD COLUMN context_json TEXT;"),
        ("pending_confirmation_json", "ALTER TABLE sessions ADD COLUMN pending_confirmation_json TEXT;"),
        ("updated_at", "ALTER TABLE sessions ADD COLUMN updated_at TEXT;"),
    ]
    for col, ddl in session_migrations:
        if col not in session_cols:
            connection.execute(ddl)

    # Backfill nulls created by ALTER TABLE without non-constant defaults in SQLite.
    connection.execute(
        "UPDATE sessions "
        "SET last_activity_at = COALESCE(last_activity_at, started_at, datetime('now')), "
        "    updated_at = COALESCE(updated_at, started_at, datetime('now')) "
        "WHERE last_activity_at IS NULL OR updated_at IS NULL;"
    )

    turn_cols = _get_table_columns(connection, "conversation_turns")
    turn_migrations: list[tuple[str, str]] = [
        ("client_message_id", "ALTER TABLE conversation_turns ADD COLUMN client_message_id TEXT;"),
        ("metadata_json", "ALTER TABLE conversation_turns ADD COLUMN metadata_json TEXT;"),
    ]
    for col, ddl in turn_migrations:
        if col not in turn_cols:
            connection.execute(ddl)

    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_sessions_owner_activity "
        "ON sessions(owner_id, status, last_activity_at);"
    )
    connection.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_turns_client_msg "
        "ON conversation_turns(session_id, client_message_id) "
        "WHERE client_message_id IS NOT NULL;"
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS browser_sessions (
            id                        INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id                TEXT NOT NULL,
            owner_id                  TEXT NOT NULL DEFAULT 'local',
            task_id                   TEXT NOT NULL,
            task_category             TEXT NOT NULL DEFAULT 'general',
            status                    TEXT NOT NULL DEFAULT 'idle',
            original_goal             TEXT NOT NULL DEFAULT '',
            latest_instruction        TEXT NOT NULL DEFAULT '',
            current_url               TEXT NOT NULL DEFAULT 'about:blank',
            current_title             TEXT NOT NULL DEFAULT '',
            active_tab_id             TEXT,
            state_json                TEXT NOT NULL,
            pending_confirmation_json TEXT,
            needs_reconciliation      INTEGER NOT NULL DEFAULT 0,
            has_blocker               INTEGER NOT NULL DEFAULT 0,
            recovery_attempts         INTEGER NOT NULL DEFAULT 0,
            expires_at                TEXT,
            created_at                TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at                TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(owner_id, session_id)
        );
        """
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_browser_sessions_status "
        "ON browser_sessions(status, needs_reconciliation, updated_at);"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_browser_sessions_owner "
        "ON browser_sessions(owner_id, updated_at);"
    )


def init_db(db_path: Path | None = None) -> Path:
    """Create and migrate tables if needed. Safe to call on every startup."""
    path = db_path or DB_PATH
    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
    with get_connection(path) as connection:
        if str(path) != ":memory:":
            try:
                connection.execute("PRAGMA journal_mode = WAL;")
            except sqlite3.DatabaseError:
                pass
        connection.executescript(schema_sql)
        _migrate_schema(connection)
        # Ensure the single profile row exists (id must be 1).
        connection.execute(
            "INSERT OR IGNORE INTO user_profile (id) VALUES (1);"
        )
        connection.commit()
    logger.info("Memory database ready at %s", path)
    return path


def list_tables(db_path: Path | None = None) -> list[str]:
    """Helper for Lesson 1 verification."""
    with get_connection(db_path) as connection:
        rows = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name;"
        ).fetchall()
    return [row["name"] for row in rows]
