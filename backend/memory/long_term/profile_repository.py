"""Long-term user profile repository.

Owns get/update for the single `user_profile` row.
Does not classify speech; does not call Gemini.
All SQL stays behind storage.get_connection().
"""

from __future__ import annotations

from backend.core.logging import get_logger
from backend.memory.models.schemas import UserProfile
from backend.memory.storage.database import get_connection, init_db

logger = get_logger(__name__)


class ProfileRepository:
    """CRUD for the durable identity card (one logical user)."""

    def __init__(self, db_path: Path | None = None) -> None:
        self._db_path = db_path
        init_db(self._db_path)

    def get(self) -> UserProfile:
        """Load the profile from SQLite."""
        with get_connection(self._db_path) as connection:
            row = connection.execute(
                """
                SELECT display_name, profession, favourite_language, study_field, notes
                FROM user_profile
                WHERE id = 1;
                """
            ).fetchone()
        if row is None:
            return UserProfile()
        return UserProfile(
            display_name=row["display_name"],
            profession=row["profession"],
            favourite_language=row["favourite_language"],
            study_field=row["study_field"],
            notes=row["notes"],
        )

    def update(self, **fields: str | None) -> UserProfile:
        """Update only provided profile fields (partial update).

        Example: update(display_name="Lakshman") leaves profession unchanged.
        """
        allowed = {
            "display_name",
            "profession",
            "favourite_language",
            "study_field",
            "notes",
        }
        updates = {key: value for key, value in fields.items() if key in allowed}
        if not updates:
            return self.get()

        assignments = ", ".join(f"{column} = ?" for column in updates)
        values = list(updates.values())

        with get_connection(self._db_path) as connection:
            connection.execute(
                f"""
                UPDATE user_profile
                SET {assignments},
                    updated_at = datetime('now')
                WHERE id = 1;
                """,
                values,
            )
            connection.commit()

        logger.info("Profile updated fields=%s", sorted(updates.keys()))
        return self.get()

    def set_display_name(self, name: str) -> UserProfile:
        """Convenience for the most common identity fact."""
        cleaned = (name or "").strip()
        if not cleaned:
            raise ValueError("display_name cannot be empty.")
        return self.update(display_name=cleaned)
