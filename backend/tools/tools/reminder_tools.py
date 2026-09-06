"""Built-in Reminder Tools for scheduling, listing, and cancelling durable reminders."""

from __future__ import annotations

from typing import Any

from backend.services.reminder_service import ReminderService
from backend.tools.tool_schema import (
    PermissionLevel,
    ToolParameter,
    ToolResult,
    ToolSchema,
)


def create_reminder_handler(message: str, trigger_time: str, recurrence: str | None = None) -> ToolResult:
    """Creates and persists a one-time or recurring reminder in the local database."""
    cleaned_msg = (message or "").strip()
    cleaned_time = (trigger_time or "").strip()

    if not cleaned_msg:
        return ToolResult(
            success=False,
            tool_name="create_reminder",
            error="Reminder message parameter cannot be empty.",
            verified=False,
        )

    if not cleaned_time:
        return ToolResult(
            success=False,
            tool_name="create_reminder",
            error="Reminder trigger_time parameter cannot be empty.",
            verified=False,
        )

    try:
        service = ReminderService.get_instance()
        reminder = service.create_reminder(cleaned_msg, cleaned_time, recurrence=recurrence)
        rec_desc = f" (recurring {reminder.recurrence})" if reminder.recurrence else ""
        return ToolResult(
            success=True,
            tool_name="create_reminder",
            result=f"Reminder #{reminder.id} created for {reminder.trigger_time}: '{reminder.message}'{rec_desc}.",
            verified=True,
            metadata=reminder.to_dict(),
        )
    except Exception as exc:
        return ToolResult(
            success=False,
            tool_name="create_reminder",
            error=f"Failed to create reminder: {exc}",
            verified=False,
        )


def list_reminders_handler(status: str = "PENDING") -> ToolResult:
    """Lists scheduled reminders, optionally filtered by status ('PENDING', 'MISSED', 'FIRED', 'CANCELLED', or 'ALL')."""
    try:
        service = ReminderService.get_instance()
        filter_status = None if status.upper() == "ALL" else status
        reminders = service.list_reminders(status=filter_status)
        if not reminders:
            status_desc = f"with status '{status}'" if status else ""
            return ToolResult(
                success=True,
                tool_name="list_reminders",
                result=f"No reminders found {status_desc}.".strip(),
                verified=True,
                metadata={"count": 0, "reminders": []},
            )

        summary_lines = [f"Found {len(reminders)} reminder(s):"]
        for r in reminders:
            rec = f" [{r.recurrence}]" if r.recurrence else ""
            summary_lines.append(f"- #{r.id} ({r.status}): '{r.message}' at {r.trigger_time}{rec}")

        return ToolResult(
            success=True,
            tool_name="list_reminders",
            result="\n".join(summary_lines),
            verified=True,
            metadata={"count": len(reminders), "reminders": [r.to_dict() for r in reminders]},
        )
    except Exception as exc:
        return ToolResult(
            success=False,
            tool_name="list_reminders",
            error=f"Failed to list reminders: {exc}",
            verified=False,
        )


def cancel_reminder_handler(reminder_id: int | None = None, query: str | None = None) -> ToolResult:
    """Cancels a scheduled reminder by its ID number or matching message text."""
    if reminder_id is None and not query:
        return ToolResult(
            success=False,
            tool_name="cancel_reminder",
            error="Must provide either reminder_id or query to cancel a reminder.",
            verified=False,
        )

    try:
        service = ReminderService.get_instance()
        cancelled = service.cancel_reminder(reminder_id=reminder_id, message_query=query)
        if cancelled:
            target = f"#{reminder_id}" if reminder_id is not None else f"matching '{query}'"
            return ToolResult(
                success=True,
                tool_name="cancel_reminder",
                result=f"Reminder {target} has been cancelled.",
                verified=True,
                metadata={"cancelled": True, "reminder_id": reminder_id, "query": query},
            )
        return ToolResult(
            success=False,
            tool_name="cancel_reminder",
            error=f"No active pending reminder found matching ID {reminder_id} or text '{query}'.",
            verified=False,
        )
    except Exception as exc:
        return ToolResult(
            success=False,
            tool_name="cancel_reminder",
            error=f"Failed to cancel reminder: {exc}",
            verified=False,
        )


CREATE_REMINDER_SCHEMA = ToolSchema(
    name="create_reminder",
    description="Create and schedule a local one-time or recurring reminder (e.g. 'in 10 minutes', 'tomorrow at 9am', 'every day at 8pm')",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="message",
            type="string",
            description="The reminder task or note text to announce to the user",
            required=True,
        ),
        ToolParameter(
            name="trigger_time",
            type="string",
            description="When to fire the reminder (e.g. 'in 5 minutes', 'tomorrow at 5pm', '2026-09-06T15:00:00')",
            required=True,
        ),
        ToolParameter(
            name="recurrence",
            type="string",
            description="Optional recurrence schedule ('daily', 'hourly', 'weekly', 'weekdays')",
            required=False,
            default=None,
        ),
    ],
)

LIST_REMINDERS_SCHEMA = ToolSchema(
    name="list_reminders",
    description="List active or past reminders",
    permission_level=PermissionLevel.READ_ONLY,
    parameters=[
        ToolParameter(
            name="status",
            type="string",
            description="Status filter: 'PENDING', 'MISSED', 'FIRED', 'CANCELLED', or 'ALL' (default: 'PENDING')",
            required=False,
            default="PENDING",
        ),
    ],
)

CANCEL_REMINDER_SCHEMA = ToolSchema(
    name="cancel_reminder",
    description="Cancel a scheduled reminder by ID or matching message query",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="reminder_id",
            type="integer",
            description="Specific numeric reminder ID to cancel",
            required=False,
            default=None,
        ),
        ToolParameter(
            name="query",
            type="string",
            description="Text query to search and cancel matching pending reminder",
            required=False,
            default=None,
        ),
    ],
)
