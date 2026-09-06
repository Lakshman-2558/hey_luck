"""Typed shapes for the Memory Engine (no database I/O here).

Models describe *what* we store. Storage repositories decide *how*.
Keeping them separate is clean architecture: UI/API can depend on models
without knowing SQLite exists.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Literal, Union

from pydantic import BaseModel, Field, model_validator
from typing_extensions import Self


class MemoryCategory(str, Enum):
    """Partitions long-term memory for semantic routing and speed."""

    PERSONAL = "personal"
    PREFERENCES = "preferences"
    GOALS = "goals"
    PROJECTS = "projects"
    SKILLS = "skills"
    TASKS = "tasks"
    REMINDERS = "reminders"
    NOTES = "notes"
    CONVERSATION = "conversation"
    SYSTEM = "system"
    OTHER = "other"


class UserProfile(BaseModel):
    """Durable identity card for the human user (one logical row)."""

    display_name: str | None = Field(default=None, max_length=100)
    profession: str | None = Field(default=None, max_length=100)
    favourite_language: str | None = Field(default=None, max_length=50)
    study_field: str | None = Field(default=None, max_length=150)
    notes: str | None = Field(default=None, max_length=1000)


class TaskPayload(BaseModel):
    """Payload for MemoryCategory.TASKS."""

    title: str = Field(..., min_length=1, max_length=500)
    status: Literal["pending", "in_progress", "completed"] = "pending"
    due_date: datetime | None = None
    completed_at: datetime | None = None

    @model_validator(mode="after")
    def check_completed_timestamp(self) -> Self:
        """Enforces completed tasks have completion timestamps."""
        if self.status == "completed":
            if not self.completed_at:
                self.completed_at = datetime.now()
        else:
            self.completed_at = None
        return self


class ReminderPayload(BaseModel):
    """Payload for MemoryCategory.REMINDERS."""

    message: str = Field(..., min_length=1, max_length=500)
    trigger_time: datetime
    is_sent: bool = False
    snooze_count: int = Field(default=0, ge=0)


class GoalPayload(BaseModel):
    """Payload for MemoryCategory.GOALS."""

    goal_description: str = Field(..., min_length=1)
    target_date: datetime | None = None
    status: Literal["active", "achieved", "abandoned"] = "active"


class PreferencePayload(BaseModel):
    """Payload for MemoryCategory.PREFERENCES."""

    pref_key: str = Field(..., min_length=1, max_length=100)
    value: Any


class ProjectPayload(BaseModel):
    """Payload for MemoryCategory.PROJECTS."""

    project_name: str = Field(..., min_length=1, max_length=200)
    repo_path: str | None = None
    tech_stack: list[str] = Field(default_factory=list)
    status: Literal["planning", "active", "completed", "paused"] = "active"


MemoryPayload = Union[
    TaskPayload,
    ReminderPayload,
    GoalPayload,
    PreferencePayload,
    ProjectPayload,
    str,
]


def _parse_payload(category_val: Any, content_val: Any) -> Any:
    """Helper to parse raw content into the appropriate domain payload model."""
    if content_val is None:
        return None

    if isinstance(content_val, BaseModel):
        return content_val

    # Resolve enum if string passed
    if isinstance(category_val, str):
        try:
            category_val = MemoryCategory(category_val)
        except ValueError:
            pass

    import json
    if isinstance(content_val, str) and (content_val.startswith("{") or content_val.startswith("[")):
        try:
            content_val = json.loads(content_val)
        except json.JSONDecodeError:
            pass

    if isinstance(content_val, dict):
        try:
            if category_val == MemoryCategory.TASKS:
                return TaskPayload(**content_val)
            elif category_val == MemoryCategory.REMINDERS:
                return ReminderPayload(**content_val)
            elif category_val == MemoryCategory.GOALS:
                return GoalPayload(**content_val)
            elif category_val == MemoryCategory.PREFERENCES:
                return PreferencePayload(**content_val)
            elif category_val == MemoryCategory.PROJECTS:
                return ProjectPayload(**content_val)
        except Exception as e:
            raise ValueError(f"Invalid payload for category {category_val}: {e}") from e

    return content_val


class MemoryItem(BaseModel):
    """A generic, metadata-rich container for all types of memory."""

    id: int | None = None
    category: MemoryCategory
    key: str | None = Field(default=None, max_length=100)
    content: MemoryPayload
    importance: float = Field(default=0.5, ge=0.0, le=1.0)
    priority: int = Field(default=0, ge=0, le=10)
    pinned: bool = False
    access_count: int = 0

    @model_validator(mode="before")
    @classmethod
    def parse_payload_by_category(cls, data: Any) -> Any:
        """Automatically parses content into the correct payload schema depending on category."""
        if not isinstance(data, dict):
            return data

        category_val = data.get("category")
        content_val = data.get("content")
        if content_val is not None:
            data["content"] = _parse_payload(category_val, content_val)

        return data


class ConversationTurn(BaseModel):
    """One message in a session transcript."""

    role: Literal["user", "assistant", "system"]
    content: str = Field(..., min_length=1)
    session_id: str | None = None
    timestamp: datetime = Field(default_factory=datetime.now)


class ClassificationResult(BaseModel):
    """The structured semantic payload returned by the Memory Classifier."""

    should_save: bool
    category: MemoryCategory | None = None
    key: str | None = Field(default=None, max_length=100)
    content: MemoryPayload | None = None
    priority: int = Field(default=0, ge=0, le=10)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    reason: str | None = Field(default=None, max_length=500)
    source: Literal["rule", "ai"] = "rule"

    @model_validator(mode="before")
    @classmethod
    def parse_payload_by_category(cls, data: Any) -> Any:
        """Automatically parses content into the correct payload schema depending on category."""
        if not isinstance(data, dict):
            return data

        category_val = data.get("category")
        content_val = data.get("content")
        if content_val is not None:
            data["content"] = _parse_payload(category_val, content_val)

        return data
