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
        return ToolResult.fail("Location sensor capability is not available on this platform.")

    mobile = pm.get_mobile_capabilities()
    if not mobile:
        return ToolResult.fail("Mobile capabilities adapter not initialized.")

    loc = mobile.get_location()
    if not loc:
        return ToolResult.fail("Current device location is unavailable or permissions are not granted.")

    return ToolResult.ok(
        data={
            "latitude": loc.latitude,
            "longitude": loc.longitude,
            "accuracy_meters": loc.accuracy_meters,
            "altitude": loc.altitude,
            "timestamp": loc.timestamp,
        },
        message=f"Current location: {loc.latitude:.4f}, {loc.longitude:.4f}",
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
    pm = get_platform_manager()
    if not pm.has_capability(PlatformCapability.MOBILE_CONTACTS):
        return ToolResult.fail("Contacts capability is not available on this platform.")

    mobile = pm.get_mobile_capabilities()
    if not mobile:
        return ToolResult.fail("Mobile capabilities adapter not initialized.")

    results = mobile.search_contacts(query)
    contacts_data = [c.model_dump() for c in results]
    return ToolResult.ok(
        data={"contacts": contacts_data, "count": len(contacts_data)},
        message=f"Found {len(contacts_data)} contact(s) matching '{query}'.",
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
    pm = get_platform_manager()
    notif = pm.get_notification_platform()
    if not notif:
        return ToolResult.fail("Notification platform not available.")

    success = notif.show_notification(title=title, message=message)
    if success:
        return ToolResult.ok(message=f"Notification '{title}' sent successfully.")
    return ToolResult.fail("Failed to deliver notification to client.")
