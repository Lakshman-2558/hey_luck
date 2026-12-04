"""Conversation memory retrieval engine for active RAM dialogue history."""

from __future__ import annotations

import re
from typing import Any

from backend.core.logging import get_logger
from backend.memory.models.schemas import ConversationTurn
from backend.memory.retrieval.types import (
    BaseRetrievalEngine,
    MemorySearchResult,
    RetrievalQuery,
    RetrievalSource,
)
from backend.memory.short_term.session_manager import SessionManager

logger = get_logger(__name__)


class ConversationRetrievalEngine(BaseRetrievalEngine):
    """Retrieves short-term conversation turns from SessionManager matching the query."""

    def __init__(self, session_manager: SessionManager | None = None) -> None:
        self._session_manager = session_manager or SessionManager()

    @property
    def name(self) -> str:
        return "conversation_engine"

    @property
    def source_type(self) -> RetrievalSource:
        return RetrievalSource.CONVERSATION

    def is_available(self) -> bool:
        return True

    def retrieve(self, query: RetrievalQuery) -> list[MemorySearchResult]:
        """Search short-term conversation turns for matching queries or recent turns."""
        turns = self._session_manager.get_history(query.session_id)
        if not turns:
            return []

        query_text = (query.query or "").strip().lower()
        query_words = set(re.findall(r"\w+", query_text)) if query_text else set()

        results: list[MemorySearchResult] = []
        total_turns = len(turns)

        for idx, turn in enumerate(turns):
            turn_words = set(re.findall(r"\w+", turn.content.lower()))

            matched = query_words.intersection(turn_words) if query_words else set()

            # Recency factor: newer turns have higher baseline weight (0.0 to 0.3)
            recency_weight = (idx + 1) / total_turns * 0.3

            # Relevance factor: keyword overlap
            relevance_weight = 0.0
            if query_words:
                match_ratio = len(matched) / len(query_words)
                relevance_weight = match_ratio * 0.7
            else:
                # If no query specified, purely recency-based
                relevance_weight = 0.5

            total_score = min(1.0, recency_weight + relevance_weight)

            if total_score > 0.1:
                results.append(
                    MemorySearchResult(
                        item=turn,
                        score=total_score,
                        source=self.source_type,
                        contributing_sources=[self.source_type],
                        engine_score=total_score,
                        text=f"{turn.role}: {turn.content}",
                        metadata={
                            "role": turn.role,
                            "turn_index": idx,
                            "matched_words": list(matched),
                            "session_id": turn.session_id,
                        },
                    )
                )

        results.sort(key=lambda r: r.score, reverse=True)
        return results[: query.limit]
