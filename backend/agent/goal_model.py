"""Goal Model representing structured user targets in the Agent Engine."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class GoalStatus(str, Enum):
    """Lifecycle statuses for an Agent Goal."""

    PENDING = "PENDING"
    PLANNING = "PLANNING"
    RUNNING = "RUNNING"
    WAITING = "WAITING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class GoalPriority(str, Enum):
    """Priority levels for Agent Goals."""

    LOW = "LOW"
    NORMAL = "NORMAL"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class Goal(BaseModel):
    """Structured model for a user's high-level goal."""

    id: str = Field(
        default_factory=lambda: f"goal_{uuid.uuid4().hex[:8]}",
        description="Unique goal identifier",
    )
    description: str = Field(..., min_length=1, description="Human-readable goal statement")
    status: GoalStatus = Field(
        default=GoalStatus.PENDING, description="Current execution lifecycle status"
    )
    priority: GoalPriority = Field(
        default=GoalPriority.NORMAL, description="Goal priority classification"
    )
    created_at: datetime = Field(default_factory=datetime.now, description="Goal creation timestamp")
    updated_at: datetime = Field(default_factory=datetime.now, description="Last status update timestamp")
    metadata: dict[str, Any] = Field(
        default_factory=dict, description="Contextual key-value attributes"
    )
    error_message: str | None = Field(
        default=None, description="Explanation if goal transitions to FAILED"
    )

    def mark_status(self, new_status: GoalStatus, error_message: str | None = None) -> None:
        """Updates the status and refreshes updated_at timestamp."""
        self.status = new_status
        self.updated_at = datetime.now()
        if error_message is not None:
            self.error_message = error_message

    def mark_planning(self) -> None:
        self.mark_status(GoalStatus.PLANNING)

    def mark_running(self) -> None:
        self.mark_status(GoalStatus.RUNNING)

    def mark_waiting(self) -> None:
        self.mark_status(GoalStatus.WAITING)

    def mark_completed(self) -> None:
        self.mark_status(GoalStatus.COMPLETED)

    def mark_failed(self, reason: str) -> None:
        self.mark_status(GoalStatus.FAILED, error_message=reason)

    def mark_cancelled(self) -> None:
        self.mark_status(GoalStatus.CANCELLED)
