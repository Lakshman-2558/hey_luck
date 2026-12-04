"""Google Workspace integration package for Gmail and Calendar."""

from backend.integrations.google.client import (
    GoogleIntegrationError,
    GoogleWorkspaceClient,
    SCOPES,
)
from backend.integrations.google.models import (
    CalendarEvent,
    EmailMessage,
    GoogleAuthStatus,
)
from backend.integrations.google.security import (
    redact_credentials_dict,
    sanitize_google_error,
    wrap_untrusted_content,
)

__all__ = [
    "GoogleWorkspaceClient",
    "GoogleIntegrationError",
    "SCOPES",
    "EmailMessage",
    "CalendarEvent",
    "GoogleAuthStatus",
    "wrap_untrusted_content",
    "sanitize_google_error",
    "redact_credentials_dict",
]
