"""Conflict Resolver for Hey Luck (Phase 2 - Lesson 10).

Determines whether classified memory input represents:
1. NEW_MEMORY (Create new database record)
2. EXPLICIT_UPDATE (Update existing database record)
3. ADDITIVE_INFO (Preserve existing data and create separate entry)
4. DUPLICATE (Skip redundant write)

Fail-Safe Principle: Prefer preserving information over silently destroying or overwriting.
"""

from __future__ import annotations

import re
from typing import Literal

from backend.core.logging import get_logger
from backend.memory.models.schemas import ClassificationResult, MemoryCategory, MemoryItem

logger = get_logger(__name__)

ResolutionAction = Literal["CREATE", "UPDATE", "DUPLICATE", "PRESERVE_BOTH"]


class ConflictResolution:
    """Encapsulates a database persistence decision."""

    def __init__(
        self,
        action: ResolutionAction,
        target_id: int | None = None,
        reason: str = "",
    ) -> None:
        self.action = action
        self.target_id = target_id
        self.reason = reason


class MemoryConflictResolver:
    """Enforces entity identity and explicit vs implicit update rules before DB mutation."""

    EXPLICIT_UPDATE_KEYWORDS = {
        "switch", "switched", "change", "changed", "update", "updated",
        "replace", "replaced", "rename", "renamed", "instead of", "now use",
        "no longer", "completed", "done", "finished", "mark"
    }

    ADDITIVE_KEYWORDS = {
        "also", "too", "in addition", "another", "plus", "as well"
    }

    def resolve(
        self,
        user_utterance: str,
        classification: ClassificationResult,
        existing_memories: list[MemoryItem],
    ) -> ConflictResolution:
        """Determines whether to insert, update, or preserve existing memories."""
        category = classification.category
        key = classification.key
        content = classification.content

        if not category:
            return ConflictResolution(action="CREATE", reason="No category specified")

        category_val = category.value if isinstance(category, MemoryCategory) else str(category)
        utterance_lower = user_utterance.lower()

        # -------------------------------------------------------------
        # 1. TASK IDENTITY RULE: Tasks never overwrite existing tasks automatically
        # -------------------------------------------------------------
        if category_val == "tasks":
            return self._resolve_task_conflict(utterance_lower, classification, existing_memories)

        # -------------------------------------------------------------
        # 2. PROJECT IDENTITY RULE: Projects never overwrite existing projects
        # -------------------------------------------------------------
        if category_val == "projects":
            return self._resolve_project_conflict(utterance_lower, classification, existing_memories)

        # -------------------------------------------------------------
        # 3. PREFERENCE & GENERAL CATEGORIES: Explicit vs Additive rules
        # -------------------------------------------------------------
        return self._resolve_general_conflict(utterance_lower, classification, existing_memories)

    def _resolve_task_conflict(
        self,
        utterance_lower: str,
        classification: ClassificationResult,
        existing_memories: list[MemoryItem],
    ) -> ConflictResolution:
        """Task identity logic: New tasks create new entries unless explicit target update is requested."""
        has_update_cue = any(kw in utterance_lower for kw in self.EXPLICIT_UPDATE_KEYWORDS)

        if has_update_cue and classification.key:
            # Search for matching existing task by title/key
            matched = next((m for m in existing_memories if m.key == classification.key), None)
            if matched and matched.id is not None:
                return ConflictResolution(
                    action="UPDATE",
                    target_id=matched.id,
                    reason=f"Explicit task update requested for '{classification.key}'",
                )

        # Fail-Safe Default for Tasks: Always create a new task record
        return ConflictResolution(
            action="CREATE",
            reason="New task entity created to preserve existing task records",
        )

    def _resolve_project_conflict(
        self,
        utterance_lower: str,
        classification: ClassificationResult,
        existing_memories: list[MemoryItem],
    ) -> ConflictResolution:
        """Project identity logic: Multiple projects coexist unless explicitly renaming an existing project."""
        new_project_name = self._extract_project_name(classification.content)
        has_update_cue = any(kw in utterance_lower for kw in self.EXPLICIT_UPDATE_KEYWORDS)

        if has_update_cue and new_project_name:
            # Find matching project by name
            for m in existing_memories:
                existing_name = self._extract_project_name(m.content)
                if existing_name and existing_name.lower() == new_project_name.lower() and m.id is not None:
                    return ConflictResolution(
                        action="UPDATE",
                        target_id=m.id,
                        reason=f"Explicit project update requested for '{existing_name}'",
                    )

        # Check for exact duplicate project name
        for m in existing_memories:
            existing_name = self._extract_project_name(m.content)
            if existing_name and existing_name.lower() == new_project_name.lower():
                return ConflictResolution(
                    action="DUPLICATE",
                    target_id=m.id,
                    reason=f"Project '{existing_name}' already exists in DB",
                )

        # Fail-Safe Default for Projects: Create new project record
        return ConflictResolution(
            action="CREATE",
            reason="New distinct project entity created",
        )

    def _resolve_general_conflict(
        self,
        utterance_lower: str,
        classification: ClassificationResult,
        existing_memories: list[MemoryItem],
    ) -> ConflictResolution:
        """Preference/Goal logic: Explicit replacement updates; additive or ambiguous preserves existing data."""
        if not classification.key:
            return ConflictResolution(action="CREATE", reason="No key specified")

        matched = next((m for m in existing_memories if m.key == classification.key), None)
        if not matched or matched.id is None:
            return ConflictResolution(action="CREATE", reason="No matching key found in existing memories")

        # Check for exact duplicate content
        if str(matched.content).strip().lower() == str(classification.content).strip().lower():
            return ConflictResolution(
                action="DUPLICATE",
                target_id=matched.id,
                reason="Identical content already stored",
            )

        has_explicit_update = any(kw in utterance_lower for kw in self.EXPLICIT_UPDATE_KEYWORDS)
        has_additive_cue = any(kw in utterance_lower for kw in self.ADDITIVE_KEYWORDS)

        if has_explicit_update:
            return ConflictResolution(
                action="UPDATE",
                target_id=matched.id,
                reason=f"Explicit user replacement cues found for key '{classification.key}'",
            )

        if has_additive_cue:
            return ConflictResolution(
                action="PRESERVE_BOTH",
                reason=f"Additive cue found for '{classification.key}'. Preserving existing memory and creating separate record.",
            )

        # Fail-Safe Default: When uncertain, preserve existing data!
        logger.info(
            "Ambiguous update cue for key '%s'. Preserving existing data by creating new record.",
            classification.key,
        )
        return ConflictResolution(
            action="PRESERVE_BOTH",
            reason="Ambiguous input. Fail-safe principle applied: preserve existing memory.",
        )

    def _extract_project_name(self, content: Any) -> str:
        """Helper to extract project_name string from dict, ProjectPayload, or str."""
        if hasattr(content, "project_name"):
            return getattr(content, "project_name")
        if isinstance(content, dict):
            return content.get("project_name", "")
        return str(content)
