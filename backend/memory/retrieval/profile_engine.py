"""Profile memory retrieval engine for durable human user identity facts."""

from __future__ import annotations

import re
from typing import Any

from backend.core.logging import get_logger
from backend.memory.long_term.profile_repository import ProfileRepository
from backend.memory.models.schemas import UserProfile
from backend.memory.retrieval.types import (
    BaseRetrievalEngine,
    MemorySearchResult,
    RetrievalQuery,
    RetrievalSource,
)

logger = get_logger(__name__)


class ProfileRetrievalEngine(BaseRetrievalEngine):
    """Retrieves identity attributes and facts from ProfileRepository."""

    def __init__(self, profile_repository: ProfileRepository | None = None) -> None:
        self._profiles = profile_repository or ProfileRepository()

    @property
    def name(self) -> str:
        return "profile_engine"

    @property
    def source_type(self) -> RetrievalSource:
        return RetrievalSource.PROFILE

    def is_available(self) -> bool:
        return True

    def retrieve(self, query: RetrievalQuery) -> list[MemorySearchResult]:
        """Match query keywords against durable profile fields."""
        profile: UserProfile = self._profiles.get()
        field_dict = {
            "display_name": profile.display_name,
            "profession": profile.profession,
            "favourite_language": profile.favourite_language,
            "study_field": profile.study_field,
            "notes": profile.notes,
        }

        # Check if profile has any set fields
        active_fields = {k: v for k, v in field_dict.items() if v}
        if not active_fields:
            return []

        query_text = (query.query or "").strip().lower()
        query_words = set(re.findall(r"\w+", query_text)) if query_text else set()

        results: list[MemorySearchResult] = []

        for field_name, value in active_fields.items():
            val_str = str(value)
            val_words = set(re.findall(r"\w+", val_str.lower()))
            field_name_words = set(re.findall(r"\w+", field_name.lower()))

            matched_val = query_words.intersection(val_words) if query_words else set()
            matched_field = query_words.intersection(field_name_words) if query_words else set()

            score = 0.0
            if query_words:
                if matched_val:
                    score += len(matched_val) * 0.4
                if matched_field:
                    score += 0.5
            else:
                # Baseline for populated profile attributes
                score = 0.5

            if score > 0.0:
                score = min(1.0, score)
                results.append(
                    MemorySearchResult(
                        item=profile,
                        score=score,
                        source=self.source_type,
                        contributing_sources=[self.source_type],
                        engine_score=score,
                        text=f"User {field_name}: {val_str}",
                        metadata={
                            "field": field_name,
                            "value": val_str,
                            "matched_words": list(matched_val | matched_field),
                        },
                    )
                )

        results.sort(key=lambda r: r.score, reverse=True)
        return results[: query.limit]
