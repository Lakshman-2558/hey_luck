"""Structured data models for user-defined Custom Tools."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any
import uuid

from pydantic import BaseModel, Field

from backend.tools.tool_schema import PermissionLevel, ToolParameter, ToolSchema


class CustomToolType(str, Enum):
    """Supported safe tool categories."""

    HTTP_REQUEST = "HTTP_REQUEST"
    SYSTEM_ACTION = "SYSTEM_ACTION"
    WORKFLOW = "WORKFLOW"


class HttpMethod(str, Enum):
    """Allowed HTTP request methods."""

    GET = "GET"
    POST = "POST"
    PUT = "PUT"
    DELETE = "DELETE"
    PATCH = "PATCH"


class HttpActionConfig(BaseModel):
    """Configuration payload for HTTP-based custom tools."""

    url_template: str = Field(
        ...,
        description="URL template with optional parameter placeholders e.g. https://api.example.com/data?q={query}",
    )
    method: HttpMethod = Field(default=HttpMethod.GET, description="HTTP request method")
    headers: dict[str, str] = Field(
        default_factory=dict, description="Header mapping with optional placeholders"
    )
    body_template: str | dict[str, Any] | None = Field(
        default=None, description="Request body template (JSON string or dict) with placeholders"
    )
    timeout_seconds: float = Field(
        default=10.0, ge=0.5, le=30.0, description="Network timeout bound in seconds"
    )
    allowed_status_codes: list[int] = Field(
        default_factory=lambda: [200, 201, 202, 204],
        description="HTTP status codes considered successful verification",
    )
    max_response_size_bytes: int = Field(
        default=1_048_576, description="Maximum permitted response payload size (1MB default)"
    )


class SystemActionConfig(BaseModel):
    """Configuration for predefined allowlisted system actions."""

    action_type: str = Field(
        ..., description="Name of the allowlisted system action (e.g. system_info, network_check)"
    )
    parameters: dict[str, Any] = Field(
        default_factory=dict, description="Static or defaulted parameter mappings"
    )


class WorkflowStep(BaseModel):
    """Individual invocation step within a sequential tool composition workflow."""

    step_id: str = Field(..., description="Unique step identifier within the workflow (e.g. step_1)")
    tool_name: str = Field(..., description="Registered tool to execute for this step")
    arguments: dict[str, Any] = Field(
        default_factory=dict,
        description="Arguments mapping supporting tool params {arg} or step outputs {step_1.result.key}",
    )
    stop_on_failure: bool = Field(
        default=True, description="Whether workflow execution halts immediately if this step fails"
    )


class WorkflowConfig(BaseModel):
    """Configuration for a multi-step structured workflow."""

    steps: list[WorkflowStep] = Field(
        default_factory=list, description="Ordered list of steps to execute sequentially"
    )
    max_steps: int = Field(default=10, le=10, description="Safety bound on maximum steps allowed")
    output_mapping: str | None = Field(
        default=None,
        description="Expression for final output payload e.g. '{step_2.result}' or None for all steps",
    )


class CustomToolOutputSchema(BaseModel):
    """Formal output schema specification for a custom tool."""

    type: str = Field(default="object", description="JSON schema type of return result")
    description: str = Field(default="Custom tool return output", description="Description of return structure")
    properties: dict[str, Any] = Field(
        default_factory=dict, description="Property field specifications for the result"
    )


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class CustomTool(BaseModel):
    """Definition and execution specification for a safe user-defined tool."""

    id: str = Field(
        default_factory=lambda: f"tool_{uuid.uuid4().hex[:12]}",
        description="Unique identifier for the custom tool",
    )
    name: str = Field(
        ...,
        min_length=1,
        max_length=64,
        description="Unique function name used in tool calls (must be valid identifier)",
    )
    description: str = Field(
        ..., min_length=1, description="Human/LLM readable purpose and capability explanation"
    )
    tool_type: CustomToolType = Field(..., description="Category: HTTP_REQUEST, SYSTEM_ACTION, WORKFLOW")
    parameters: list[ToolParameter] = Field(
        default_factory=list, description="List of accepted parameters"
    )
    output_schema: CustomToolOutputSchema | None = Field(
        default=None, description="Optional formal return structure schema"
    )
    permission_level: PermissionLevel = Field(
        default=PermissionLevel.LOW_RISK, description="Risk classification tier"
    )
    requires_confirmation: bool = Field(
        default=False, description="Whether explicit user confirmation is always required"
    )
    is_enabled: bool = Field(
        default=True, description="Whether tool is enabled and registered in ToolRegistry"
    )

    # Category-specific configurations (mutually exclusive based on tool_type)
    http_config: HttpActionConfig | None = Field(
        default=None, description="Configuration when tool_type is HTTP_REQUEST"
    )
    system_config: SystemActionConfig | None = Field(
        default=None, description="Configuration when tool_type is SYSTEM_ACTION"
    )
    workflow_config: WorkflowConfig | None = Field(
        default=None, description="Configuration when tool_type is WORKFLOW"
    )

    created_at: str = Field(default_factory=_utc_now_iso, description="UTC creation timestamp")
    updated_at: str = Field(default_factory=_utc_now_iso, description="UTC last update timestamp")
    metadata: dict[str, Any] = Field(
        default_factory=dict, description="Auxiliary properties or author/version information"
    )

    def to_tool_schema(self) -> ToolSchema:
        """Converts the CustomTool definition to the standard internal ToolSchema.
        
        Enforces security rule: mutating HTTP actions (POST/PUT/DELETE/PATCH) or tools
        with requires_confirmation=True automatically escalate to CONFIRMATION_REQUIRED.
        """
        effective_level = self.permission_level

        if self.requires_confirmation:
            effective_level = PermissionLevel.CONFIRMATION_REQUIRED
        elif self.tool_type == CustomToolType.HTTP_REQUEST and self.http_config:
            if self.http_config.method in (
                HttpMethod.POST,
                HttpMethod.PUT,
                HttpMethod.DELETE,
                HttpMethod.PATCH,
            ):
                effective_level = PermissionLevel.CONFIRMATION_REQUIRED

        return ToolSchema(
            name=self.name,
            description=self.description,
            parameters=self.parameters,
            permission_level=effective_level,
        )
