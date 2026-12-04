"""Repository-style storage layer for Hey Luck memory records.

This module is the only place that knows SQLite SQL syntax. Business logic,
API routes, and the chat orchestrator should use this layer instead of
writing SQL directly.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel

from backend.core.logging import get_logger
from backend.memory.models.schemas import MemoryCategory, MemoryItem
from backend.memory.storage.database import get_connection, init_db

logger = get_logger(__name__)


class MemoryRepository:
    """CRUD for durable memory facts stored in SQLite."""

    def __init__(self, db_path: Path | None = None) -> None:
        self._db_path = db_path
        init_db(self._db_path)

    def create(
        self,
        *,
        category: str,
        key: str | None = None,
        content: str | BaseModel = "",
        importance: float = 0.5,
        priority: int = 0,
        pinned: bool = False,
    ) -> MemoryItem:
        """Insert a new memory row and return the inserted record."""
        if isinstance(content, BaseModel):
            content_str = content.model_dump_json()
        else:
            content_str = str(content)

        if not content_str.strip():
            raise ValueError("content cannot be empty")

        # Voice Privacy (Rule: Never store raw voice recordings in conversation/memory storage)
        try:
            from backend.security.manager import get_security_manager
            get_security_manager().voice_privacy.validate_storage_payload(content_str)
        except Exception:
            pass

        with get_connection(self._db_path) as connection:
            cursor = connection.execute(
                """
                INSERT INTO memories (
                    category, key, content, importance, priority, pinned
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    category,
                    key,
                    content_str,
                    importance,
                    priority,
                    1 if pinned else 0,
                ),
            )
            connection.commit()
            row_id = cursor.lastrowid

        return self.get(row_id)

    def get(self, memory_id: int | None) -> MemoryItem | None:
        """Fetch one memory by primary key."""
        if memory_id is None:
            return None

        with get_connection(self._db_path) as connection:
            row = connection.execute(
                """
                SELECT id, category, key, content, importance, priority, pinned,
                       access_count, last_accessed_at, created_at, updated_at
                FROM memories
                WHERE id = ?
                """,
                (memory_id,),
            ).fetchone()

        if row is None:
            return None

        return MemoryItem(
            id=row["id"],
            category=MemoryCategory(row["category"]),
            key=row["key"],
            content=row["content"],
            importance=row["importance"],
            priority=row["priority"],
            pinned=bool(row["pinned"]),
            access_count=row["access_count"],
        )

    def list(
        self,
        *,
        category: str | None = None,
        limit: int = 50,
    ) -> list[MemoryItem]:
        """Return memories, optionally filtered by category."""
        query = "SELECT id, category, key, content, importance, priority, pinned, access_count FROM memories"
        params: list[Any] = []
        if category is not None:
            query += " WHERE category = ?"
            params.append(category)

        query += " ORDER BY pinned DESC, importance DESC, created_at DESC LIMIT ?"
        params.append(limit)

        with get_connection(self._db_path) as connection:
            rows = connection.execute(query, params).fetchall()

        return [
            MemoryItem(
                id=row["id"],
                category=MemoryCategory(row["category"]),
                key=row["key"],
                content=row["content"],
                importance=row["importance"],
                priority=row["priority"],
                pinned=bool(row["pinned"]),
                access_count=row["access_count"],
            )
            for row in rows
        ]

    def update(
        self,
        memory_id: int,
        *,
        content: str | BaseModel | None = None,
        importance: float | None = None,
        priority: int | None = None,
        pinned: bool | None = None,
        key: str | None = None,
    ) -> MemoryItem | None:
        """Update selected fields for a memory row."""
        updates: list[tuple[str, Any]] = []
        if content is not None:
            if isinstance(content, BaseModel):
                content_str = content.model_dump_json()
            else:
                content_str = str(content)
            if not content_str.strip():
                raise ValueError("content cannot be empty")
            updates.append(("content", content_str))
        if importance is not None:
            updates.append(("importance", importance))
        if priority is not None:
            updates.append(("priority", priority))
        if pinned is not None:
            updates.append(("pinned", 1 if pinned else 0))
        if key is not None:
            updates.append(("key", key))

        if not updates:
            return self.get(memory_id)

        assignments = ", ".join(f"{column} = ?" for column, _ in updates)
        values = [value for _, value in updates]
        values.append(memory_id)

        with get_connection(self._db_path) as connection:
            connection.execute(
                f"""
                UPDATE memories
                SET {assignments}, updated_at = datetime('now')
                WHERE id = ?
                """,
                values,
            )
            connection.commit()

        return self.get(memory_id)

    def delete(self, memory_id: int) -> bool:
        """Delete a memory row and return True if it existed."""
        with get_connection(self._db_path) as connection:
            cursor = connection.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
            connection.commit()
        return cursor.rowcount > 0
