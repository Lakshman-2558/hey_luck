"""Google Calendar tools for listing, retrieving, creating, updating, and deleting calendar events."""

from __future__ import annotations

from typing import Any

from backend.core.logging import get_logger
from backend.integrations.google.client import GoogleWorkspaceClient
from backend.integrations.google.security import sanitize_google_error, wrap_untrusted_content
from backend.tools.execution_context import ExecutionContext
from backend.tools.task_verifier import TaskVerifier
from backend.tools.tool_schema import PermissionLevel, ToolParameter, ToolResult, ToolSchema

logger = get_logger(__name__)

# Module-level default client
_DEFAULT_CALENDAR_CLIENT: GoogleWorkspaceClient | None = None


def get_calendar_client() -> GoogleWorkspaceClient:
    """Returns or creates the GoogleWorkspaceClient instance for Calendar tools."""
    global _DEFAULT_CALENDAR_CLIENT
    if _DEFAULT_CALENDAR_CLIENT is None:
        _DEFAULT_CALENDAR_CLIENT = GoogleWorkspaceClient()
    return _DEFAULT_CALENDAR_CLIENT


def set_calendar_client(client: GoogleWorkspaceClient | None) -> None:
    """Sets the GoogleWorkspaceClient instance (used for testing and injection)."""
    global _DEFAULT_CALENDAR_CLIENT
    _DEFAULT_CALENDAR_CLIENT = client


# -----------------------------------------------------------------------------
# SCHEMAS
# -----------------------------------------------------------------------------

LIST_CALENDAR_EVENTS_SCHEMA = ToolSchema(
    name="list_calendar_events",
    description="Lists upcoming events on the user's primary Google Calendar.",
    parameters=[
        ToolParameter(
            name="time_min",
            type="string",
            description="Lower bound (inclusive) for event start time in ISO 8601 format (e.g. '2026-09-08T00:00:00Z')",
            required=False,
            default=None,
        ),
        ToolParameter(
            name="time_max",
            type="string",
            description="Upper bound (exclusive) for event start time in ISO 8601 format",
            required=False,
            default=None,
        ),
        ToolParameter(
            name="max_results",
            type="integer",
            description="Maximum number of events to retrieve (1-20)",
            required=False,
            default=10,
        ),
    ],
    permission_level=PermissionLevel.LOW_RISK,
)

GET_CALENDAR_EVENT_SCHEMA = ToolSchema(
    name="get_calendar_event",
    description="Retrieves full details for a single calendar event by event ID.",
    parameters=[
        ToolParameter(
            name="event_id",
            type="string",
            description="Unique Google Calendar event ID",
            required=True,
        )
    ],
    permission_level=PermissionLevel.LOW_RISK,
)

CREATE_CALENDAR_EVENT_SCHEMA = ToolSchema(
    name="create_calendar_event",
    description="Creates a new event on Google Calendar. Requires user confirmation.",
    parameters=[
        ToolParameter(
            name="summary",
            type="string",
            description="Event title or subject",
            required=True,
        ),
        ToolParameter(
            name="start_time",
            type="string",
            description="Start time in ISO 8601 format (e.g. '2026-09-10T14:00:00Z')",
            required=True,
        ),
        ToolParameter(
            name="end_time",
            type="string",
            description="End time in ISO 8601 format (e.g. '2026-09-10T15:00:00Z')",
            required=True,
        ),
        ToolParameter(
            name="description",
            type="string",
            description="Optional detailed description or meeting agenda",
            required=False,
            default=None,
        ),
        ToolParameter(
            name="location",
            type="string",
            description="Optional event location or video call link",
            required=False,
            default=None,
        ),
        ToolParameter(
            name="attendees",
            type="array",
            description="Optional list of attendee email addresses",
            required=False,
            default=[],
        ),
    ],
    permission_level=PermissionLevel.CONFIRMATION_REQUIRED,
)

UPDATE_CALENDAR_EVENT_SCHEMA = ToolSchema(
    name="update_calendar_event",
    description="Updates fields of an existing calendar event. Requires user confirmation.",
    parameters=[
        ToolParameter(
            name="event_id",
            type="string",
            description="ID of event to update",
            required=True,
        ),
        ToolParameter(
            name="summary",
            type="string",
            description="New title",
            required=False,
            default=None,
        ),
        ToolParameter(
            name="start_time",
            type="string",
            description="New start ISO 8601 datetime",
            required=False,
            default=None,
        ),
        ToolParameter(
            name="end_time",
            type="string",
            description="New end ISO 8601 datetime",
            required=False,
            default=None,
        ),
        ToolParameter(
            name="description",
            type="string",
            description="New description",
            required=False,
            default=None,
        ),
        ToolParameter(
            name="location",
            type="string",
            description="New location",
            required=False,
            default=None,
        ),
    ],
    permission_level=PermissionLevel.CONFIRMATION_REQUIRED,
)

DELETE_CALENDAR_EVENT_SCHEMA = ToolSchema(
    name="delete_calendar_event",
    description="Deletes an event from Google Calendar. Destructive action requiring user confirmation.",
    parameters=[
        ToolParameter(
            name="event_id",
            type="string",
            description="ID of the event to permanently delete",
            required=True,
        )
    ],
    permission_level=PermissionLevel.CONFIRMATION_REQUIRED,
)


# -----------------------------------------------------------------------------
# HANDLERS
# -----------------------------------------------------------------------------

def list_calendar_events_handler(
    time_min: str | None = None,
    time_max: str | None = None,
    max_results: int = 10,
    client: GoogleWorkspaceClient | None = None,
) -> ToolResult:
    """Lists calendar events and applies untrusted data wrapping on descriptions."""
    cal_client = client or get_calendar_client()
    try:
        events = cal_client.list_calendar_events(
            time_min=time_min, time_max=time_max, max_results=max_results
        )
        sanitized_events: list[dict[str, Any]] = []
        for e in events:
            e_dict = e.model_dump()
            if e.description:
                e_dict["description"] = wrap_untrusted_content(e.description, source_type="CALENDAR")
            sanitized_events.append(e_dict)

        ctx = ExecutionContext.get_instance()
        ctx.update_observation("latest_calendar_list", {"count": len(sanitized_events)})

        return ToolResult(
            success=True,
            tool_name="list_calendar_events",
            result=sanitized_events,
            verified=True,
            metadata={"count": len(sanitized_events)},
        )
    except Exception as e:
        clean_err = sanitize_google_error(e)
        logger.error("[CALENDAR_TOOL] List events error: %s", clean_err)
        return ToolResult(
            success=False,
            tool_name="list_calendar_events",
            error=f"Failed to list calendar events: {clean_err}",
            verified=False,
        )


def get_calendar_event_handler(
    event_id: str,
    client: GoogleWorkspaceClient | None = None,
) -> ToolResult:
    """Gets a single calendar event by ID."""
    if not event_id or not str(event_id).strip():
        return ToolResult(
            success=False,
            tool_name="get_calendar_event",
            error="Parameter 'event_id' is required.",
            verified=False,
        )

    cal_client = client or get_calendar_client()
    try:
        event = cal_client.get_calendar_event(event_id.strip())
        if not event:
            return ToolResult(
                success=False,
                tool_name="get_calendar_event",
                error=f"Calendar event '{event_id}' not found.",
                verified=False,
            )

        e_dict = event.model_dump()
        if event.description:
            e_dict["description"] = wrap_untrusted_content(event.description, source_type="CALENDAR")

        ctx = ExecutionContext.get_instance()
        ctx.update_observation("last_inspected_event", {"id": event.id, "summary": event.summary})

        return ToolResult(
            success=True,
            tool_name="get_calendar_event",
            result=e_dict,
            verified=True,
            metadata={"event_id": event.id, "summary": event.summary},
        )
    except Exception as e:
        clean_err = sanitize_google_error(e)
        logger.error("[CALENDAR_TOOL] Get event error: %s", clean_err)
        return ToolResult(
            success=False,
            tool_name="get_calendar_event",
            error=f"Failed to get calendar event '{event_id}': {clean_err}",
            verified=False,
        )


def create_calendar_event_handler(
    summary: str,
    start_time: str,
    end_time: str,
    description: str | None = None,
    location: str | None = None,
    attendees: Any = None,
    client: GoogleWorkspaceClient | None = None,
) -> ToolResult:
    """Creates a calendar event and verifies resulting event object."""
    if not summary or not str(summary).strip():
        return ToolResult(
            success=False,
            tool_name="create_calendar_event",
            error="Event 'summary' is required.",
            verified=False,
        )

    attendee_list = []
    if isinstance(attendees, list):
        attendee_list = [str(a).strip() for a in attendees if str(a).strip()]
    elif isinstance(attendees, str) and attendees.strip():
        attendee_list = [a.strip() for a in attendees.split(",") if a.strip()]

    cal_client = client or get_calendar_client()
    try:
        created = cal_client.create_calendar_event(
            summary=summary,
            start_time=start_time,
            end_time=end_time,
            description=description,
            location=location,
            attendees=attendee_list,
        )
        verif = TaskVerifier.verify_calendar_event(
            created, expected_summary=summary, expected_start=start_time
        )

        ctx = ExecutionContext.get_instance()
        ctx.record_step_completion(
            step_name="create_calendar_event",
            action="create_calendar_event",
            result=created.model_dump(),
            verified=verif.verified,
        )

        return ToolResult(
            success=verif.verified,
            tool_name="create_calendar_event",
            result=created.model_dump(),
            verified=verif.verified,
            metadata={"verification": verif.to_dict()},
        )
    except Exception as e:
        clean_err = sanitize_google_error(e)
        logger.error("[CALENDAR_TOOL] Create event error: %s", clean_err)
        return ToolResult(
            success=False,
            tool_name="create_calendar_event",
            error=f"Failed to create calendar event: {clean_err}",
            verified=False,
        )


def update_calendar_event_handler(
    event_id: str,
    summary: str | None = None,
    start_time: str | None = None,
    end_time: str | None = None,
    description: str | None = None,
    location: str | None = None,
    client: GoogleWorkspaceClient | None = None,
) -> ToolResult:
    """Updates a calendar event and verifies updated state."""
    if not event_id:
        return ToolResult(
            success=False,
            tool_name="update_calendar_event",
            error="Parameter 'event_id' is required.",
            verified=False,
        )

    updates: dict[str, Any] = {}
    if summary is not None:
        updates["summary"] = summary
    if start_time is not None:
        updates["start_time"] = start_time
    if end_time is not None:
        updates["end_time"] = end_time
    if description is not None:
        updates["description"] = description
    if location is not None:
        updates["location"] = location

    cal_client = client or get_calendar_client()
    try:
        updated = cal_client.update_calendar_event(event_id, updates)
        verif = TaskVerifier.verify_calendar_event(
            updated, expected_summary=summary, expected_start=start_time
        )

        ctx = ExecutionContext.get_instance()
        ctx.record_step_completion(
            step_name="update_calendar_event",
            action="update_calendar_event",
            result=updated.model_dump(),
            verified=verif.verified,
        )

        return ToolResult(
            success=verif.verified,
            tool_name="update_calendar_event",
            result=updated.model_dump(),
            verified=verif.verified,
            metadata={"verification": verif.to_dict()},
        )
    except Exception as e:
        clean_err = sanitize_google_error(e)
        logger.error("[CALENDAR_TOOL] Update event error: %s", clean_err)
        return ToolResult(
            success=False,
            tool_name="update_calendar_event",
            error=f"Failed to update calendar event '{event_id}': {clean_err}",
            verified=False,
        )


def delete_calendar_event_handler(
    event_id: str,
    client: GoogleWorkspaceClient | None = None,
) -> ToolResult:
    """Deletes an event from Google Calendar and verifies removal."""
    if not event_id:
        return ToolResult(
            success=False,
            tool_name="delete_calendar_event",
            error="Parameter 'event_id' is required.",
            verified=False,
        )

    cal_client = client or get_calendar_client()
    try:
        deleted = cal_client.delete_calendar_event(event_id)
        verif = TaskVerifier.verify_calendar_event_deleted(event_id, deletion_confirmed=deleted)

        ctx = ExecutionContext.get_instance()
        ctx.record_step_completion(
            step_name="delete_calendar_event",
            action="delete_calendar_event",
            result={"event_id": event_id, "deleted": deleted},
            verified=verif.verified,
        )

        return ToolResult(
            success=verif.verified,
            tool_name="delete_calendar_event",
            result={"event_id": event_id, "deleted": deleted},
            verified=verif.verified,
            metadata={"verification": verif.to_dict()},
        )
    except Exception as e:
        clean_err = sanitize_google_error(e)
        logger.error("[CALENDAR_TOOL] Delete event error: %s", clean_err)
        return ToolResult(
            success=False,
            tool_name="delete_calendar_event",
            error=f"Failed to delete calendar event '{event_id}': {clean_err}",
            verified=False,
        )
