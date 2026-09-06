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
    """Open a SQLite connection with foreign keys enabled."""
    path = db_path or DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON;")
    return connection


def init_db(db_path: Path | None = None) -> Path:
    """Create tables if they do not exist. Safe to call on every startup."""
    path = db_path or DB_PATH
    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
    with get_connection(path) as connection:
        connection.executescript(schema_sql)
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
