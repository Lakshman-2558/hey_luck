"""Plan and PlanStep models representing structured execution graphs."""

from __future__ import annotations

import uuid
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

from backend.tools.tool_schema import ToolResult


class StepStatus(str, Enum):
    """Lifecycle statuses for an individual plan step."""

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"
    CANCELLED = "CANCELLED"


class PlanStep(BaseModel):
    """Structured representation of a single step within an Agent Plan."""

    id: str = Field(
        default_factory=lambda: f"step_{uuid.uuid4().hex[:6]}",
        description="Unique step identifier",
    )
    description: str = Field(..., min_length=1, description="Human description of step action")
    tool_name: str = Field(..., min_length=1, description="Target tool name to invoke")
    arguments: dict[str, Any] = Field(
        default_factory=dict, description="Key-value arguments for tool execution"
    )
    dependencies: list[str] = Field(
        default_factory=list, description="IDs of steps that must complete before this step"
    )
    status: StepStatus = Field(
        default=StepStatus.PENDING, description="Current execution status of step"
    )
    result: ToolResult | None = Field(
        default=None, description="Outcome produced by ToolExecutor upon completion"
    )
    error_message: str | None = Field(
        default=None, description="Error details if step execution fails"
    )

    def mark_running(self) -> None:
        self.status = StepStatus.RUNNING

    def mark_completed(self, result: ToolResult) -> None:
        self.status = StepStatus.COMPLETED
        self.result = result

    def mark_failed(self, error_message: str, result: ToolResult | None = None) -> None:
        self.status = StepStatus.FAILED
        self.error_message = error_message
        if result:
            self.result = result

    def mark_skipped(self, reason: str = "Dependency failed") -> None:
        self.status = StepStatus.SKIPPED
        self.error_message = reason


class Plan(BaseModel):
    """Structured container for an ordered sequence of PlanSteps fulfilling a Goal."""

    id: str = Field(
        default_factory=lambda: f"plan_{uuid.uuid4().hex[:8]}",
        description="Unique plan identifier",
    )
    goal_id: str = Field(..., min_length=1, description="Associated goal identifier")
    steps: list[PlanStep] = Field(
        default_factory=list, description="Ordered list of steps forming the plan"
    )

    def get_step(self, step_id: str) -> PlanStep | None:
        """Retrieves a step by its ID."""
        for step in self.steps:
            if step.id == step_id:
                return step
        return None

    def get_next_executable_step(self) -> PlanStep | None:
        """Finds the next PENDING step whose dependencies have all COMPLETED."""
        completed_step_ids = {s.id for s in self.steps if s.status == StepStatus.COMPLETED}

        for step in self.steps:
            if step.status != StepStatus.PENDING:
                continue

            # Check if all dependencies are satisfied
            deps_satisfied = all(dep_id in completed_step_ids for dep_id in step.dependencies)
            if deps_satisfied:
                return step

        return None

    def is_complete(self) -> bool:
        """Returns True if every step is COMPLETED, FAILED, SKIPPED, or CANCELLED."""
        return all(s.status in (StepStatus.COMPLETED, StepStatus.SKIPPED, StepStatus.FAILED, StepStatus.CANCELLED) for s in self.steps)

    def is_successful(self) -> bool:
        """Returns True if all steps completed successfully without failures."""
        return len(self.steps) > 0 and all(s.status == StepStatus.COMPLETED for s in self.steps)

    def has_failures(self) -> bool:
        """Returns True if any step in the plan failed."""
        return any(s.status == StepStatus.FAILED for s in self.steps)
