"""In-memory Session & Short-Term Conversation Manager for Hey Luck.

Manages active conversation turns in RAM, enabling fast dialogue history retrieval
and pronoun resolution without cluttering persistent SQLite database tables.
"""

from __future__ import annotations

import uuid
from typing import Literal

from backend.core.logging import get_logger
from backend.memory.models.schemas import ConversationTurn

logger = get_logger(__name__)


class SessionManager:
    """Manages short-term conversation histories in RAM."""

    def __init__(self, *, max_history_turns: int = 20) -> None:
        self._max_history_turns = max_history_turns
        self._sessions: dict[str, list[ConversationTurn]] = {}
        self._active_session_id: str = self.start_session("default")

    def start_session(self, session_id: str | None = None) -> str:
        """Start a new session or set the active session ID."""
        sid = session_id.strip() if session_id and session_id.strip() else f"session_{uuid.uuid4().hex[:8]}"
        if sid not in self._sessions:
            self._sessions[sid] = []
            logger.info("Started new in-memory conversation session: %s", sid)
        self._active_session_id = sid
        return sid

    @property
    def active_session_id(self) -> str:
        """Return the currently active session ID."""
        return self._active_session_id

    def add_message(
        self,
        role: Literal["user", "assistant", "system"],
        content: str,
        *,
        session_id: str | None = None,
    ) -> ConversationTurn:
        """Add a structured message to the specified (or active) session in RAM."""
        sid = session_id or self._active_session_id
        if sid not in self._sessions:
            self.start_session(sid)

        cleaned_content = (content or "").strip()
        if not cleaned_content:
            raise ValueError("Message content cannot be empty.")

        turn = ConversationTurn(
            role=role,
            content=cleaned_content,
            session_id=sid,
        )

        self._sessions[sid].append(turn)

        # Enforce history limit in RAM
        if len(self._sessions[sid]) > self._max_history_turns:
            self._sessions[sid] = self._sessions[sid][-self._max_history_turns :]

        return turn

    def get_history(self, session_id: str | None = None) -> list[ConversationTurn]:
        """Retrieve full list of structured ConversationTurn objects for a session."""
        sid = session_id or self._active_session_id
        return list(self._sessions.get(sid, []))

    def get_recent_history(
        self,
        limit: int = 8,
        session_id: str | None = None,
    ) -> list[dict[str, str]]:
        """Return recent messages formatted as dictionaries for GeminiService."""
        turns = self.get_history(session_id)
        recent = turns[-limit:] if limit > 0 else turns

        return [
            {
                "role": turn.role,
                "content": turn.content,
            }
            for turn in recent
        ]

    def clear_session(self, session_id: str | None = None) -> None:
        """Clear session messages in RAM without affecting SQLite long-term memories."""
        sid = session_id or self._active_session_id
        if sid in self._sessions:
            self._sessions[sid].clear()
            logger.info("Cleared RAM conversation history for session: %s", sid)

    def list_active_sessions(self) -> list[str]:
        """Return list of active session IDs currently tracked in RAM."""
        return list(self._sessions.keys())
