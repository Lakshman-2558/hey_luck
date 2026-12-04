"""Thread-safe safe audit logging for security events and tool invocations.

Maintains non-sensitive audit metadata without recording credentials, raw audio,
or confidential parameters.
"""

from __future__ import annotations

import threading
from collections import deque
from typing import Any

from backend.core.logging import get_logger
from backend.security.sanitizer import SecretSanitizer
from backend.security.types import AuditEvent

logger = get_logger(__name__)


class AuditLogger:
    """Thread-safe collector of security audit events with automatic secret redaction."""

    def __init__(self, max_records: int = 1000) -> None:
        self._max_records = max_records
        self._records: deque[AuditEvent] = deque(maxlen=max_records)
        self._lock = threading.Lock()

    def record_event(
        self,
        *,
        event_type: str,
        component: str,
        action: str,
        status: str,
        auth_method: str = "NONE",
        metadata: dict[str, Any] | None = None,
    ) -> AuditEvent:
        """Sanitize metadata and record an audit event."""
        safe_meta = SecretSanitizer.sanitize_dict(metadata or {})
        event = AuditEvent.create(
            event_type=event_type,
            component=component,
            action=action,
            status=status,
            auth_method=auth_method,
            metadata=safe_meta,
        )
        with self._lock:
            self._records.append(event)

        logger.debug(
            "[AUDIT] %s | %s | %s | status=%s auth=%s",
            event_type,
            component,
            action,
            status,
            auth_method,
        )
        return event

    def get_events(
        self,
        limit: int = 100,
        component: str | None = None,
        event_type: str | None = None,
    ) -> list[AuditEvent]:
        """Retrieve recent audit events matching optional filters."""
        with self._lock:
            events = list(self._records)

        filtered = [
            e for e in events
            if (component is None or e.component == component)
            and (event_type is None or e.event_type == event_type)
        ]
        return filtered[-limit:]

    def clear(self) -> None:
        """Clear recorded audit events (used for test teardown)."""
        with self._lock:
            self._records.clear()
