"""Mobile-specific platform tools (Location, Contacts, Notifications)."""

from __future__ import annotations

from typing import Any
from backend.platform.manager import get_platform_manager
from backend.platform.types import PlatformCapability
from backend.tools.tool_schema import PermissionLevel, ToolParameter, ToolResult, ToolSchema

GET_CURRENT_LOCATION_SCHEMA = ToolSchema(
    name="get_current_location",
    description="Retrieves the current GPS coordinates and location reported by the mobile device.",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[],
)


def get_current_location_handler(**kwargs: Any) -> ToolResult:
    """Retrieves current mobile location via PlatformManager."""
    pm = get_platform_manager()
    if not pm.has_capability(PlatformCapability.MOBILE_SENSORS):
        return ToolResult(
            success=False,
            tool_name="get_current_location",
            error="Location sensor capability is not available on this platform.",
            verified=False,
        )

    mobile = pm.get_mobile_capabilities()
    if not mobile:
        return ToolResult(
            success=False,
            tool_name="get_current_location",
            error="Mobile capabilities adapter not initialized.",
            verified=False,
        )

    try:
        loc = mobile.get_location()
    except Exception as exc:
        return ToolResult(
            success=False,
            tool_name="get_current_location",
            error=f"Failed to retrieve device location: {exc}",
            verified=False,
        )

    if not loc:
        return ToolResult(
            success=False,
            tool_name="get_current_location",
            error="Current device location is unavailable or permissions are not granted.",
            verified=False,
        )

    location_data = {
        "latitude": loc.latitude,
        "longitude": loc.longitude,
        "accuracy_meters": loc.accuracy_meters,
        "altitude": loc.altitude,
        "timestamp": loc.timestamp,
    }
    return ToolResult(
        success=True,
        tool_name="get_current_location",
        result=location_data,
        verified=True,
        metadata={"message": f"Current location: {loc.latitude:.4f}, {loc.longitude:.4f}"},
    )


SEARCH_CONTACTS_SCHEMA = ToolSchema(
    name="search_contacts",
    description="Searches address book contacts on the mobile device by name, email, or phone number.",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="query",
            type="string",
            description="Name, email, or phone number to search for.",
            required=True,
        )
    ],
)


def search_contacts_handler(query: str, **kwargs: Any) -> ToolResult:
    """Searches contacts via MobileCapabilities."""
    cleaned_query = (query or "").strip()
    if not cleaned_query:
        return ToolResult(
            success=False,
            tool_name="search_contacts",
            error="Contact search query cannot be empty.",
            verified=False,
        )

    pm = get_platform_manager()
    if not pm.has_capability(PlatformCapability.MOBILE_CONTACTS):
        return ToolResult(
            success=False,
            tool_name="search_contacts",
            error="Contacts capability is not available on this platform.",
            verified=False,
        )

    mobile = pm.get_mobile_capabilities()
    if not mobile:
        return ToolResult(
            success=False,
            tool_name="search_contacts",
            error="Mobile capabilities adapter not initialized.",
            verified=False,
        )

    try:
        results = mobile.search_contacts(cleaned_query)
    except Exception as exc:
        return ToolResult(
            success=False,
            tool_name="search_contacts",
            error=f"Contact search failed: {exc}",
            verified=False,
        )

    contacts_data = [c.model_dump() if hasattr(c, "model_dump") else dict(c) for c in (results or [])]
    return ToolResult(
        success=True,
        tool_name="search_contacts",
        result={"contacts": contacts_data, "count": len(contacts_data)},
        verified=True,
        metadata={"message": f"Found {len(contacts_data)} contact(s) matching '{cleaned_query}'."},
    )


SEND_MOBILE_NOTIFICATION_SCHEMA = ToolSchema(
    name="send_mobile_notification",
    description="Pushes a notification message to the connected mobile device.",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="title",
            type="string",
            description="Title of the notification.",
            required=True,
        ),
        ToolParameter(
            name="message",
            type="string",
            description="Notification body text.",
            required=True,
        ),
    ],
)


def send_mobile_notification_handler(title: str, message: str, **kwargs: Any) -> ToolResult:
    """Sends notification to mobile client."""
    cleaned_title = (title or "").strip()
    cleaned_msg = (message or "").strip()
    if not cleaned_title or not cleaned_msg:
        return ToolResult(
            success=False,
            tool_name="send_mobile_notification",
            error="Notification title and message cannot be empty.",
            verified=False,
        )

    pm = get_platform_manager()
    notif = pm.get_notification_platform()
    if not notif:
        return ToolResult(
            success=False,
            tool_name="send_mobile_notification",
            error="Notification platform not available.",
            verified=False,
        )

    try:
        success = notif.show_notification(title=cleaned_title, message=cleaned_msg)
    except Exception as exc:
        return ToolResult(
            success=False,
            tool_name="send_mobile_notification",
            error=f"Notification dispatch failed: {exc}",
            verified=False,
        )

    if success:
        return ToolResult(
            success=True,
            tool_name="send_mobile_notification",
            result=f"Notification '{cleaned_title}' sent successfully.",
            verified=True,
            metadata={"title": cleaned_title},
        )
    return ToolResult(
        success=False,
        tool_name="send_mobile_notification",
        error="Failed to deliver notification to client.",
        verified=False,
    )
