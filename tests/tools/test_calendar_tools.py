"""Unit tests for Google Calendar tools, ToolExecutor permission checks, and verification."""

import unittest

from backend.integrations.google.client import GoogleWorkspaceClient
from backend.tools.execution_context import ExecutionContext
from backend.tools.permission_manager import PermissionManager
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import ToolRequest
from backend.tools.tools.calendar_tools import (
    CREATE_CALENDAR_EVENT_SCHEMA,
    DELETE_CALENDAR_EVENT_SCHEMA,
    GET_CALENDAR_EVENT_SCHEMA,
    LIST_CALENDAR_EVENTS_SCHEMA,
    UPDATE_CALENDAR_EVENT_SCHEMA,
    create_calendar_event_handler,
    delete_calendar_event_handler,
    get_calendar_event_handler,
    list_calendar_events_handler,
    set_calendar_client,
    update_calendar_event_handler,
)
from tests.integrations.test_google_client import MockGoogleAdapter


class TestCalendarTools(unittest.TestCase):
    """Verifies Calendar tools behavior through ToolExecutor with permission gates."""

    def setUp(self) -> None:
        ExecutionContext.reset_instance()
        self.mock_adapter = MockGoogleAdapter()
        self.client = GoogleWorkspaceClient(mock_adapter=self.mock_adapter)
        set_calendar_client(self.client)

        self.registry = ToolRegistry()
        self.registry.register(LIST_CALENDAR_EVENTS_SCHEMA, list_calendar_events_handler)
        self.registry.register(GET_CALENDAR_EVENT_SCHEMA, get_calendar_event_handler)
        self.registry.register(CREATE_CALENDAR_EVENT_SCHEMA, create_calendar_event_handler)
        self.registry.register(UPDATE_CALENDAR_EVENT_SCHEMA, update_calendar_event_handler)
        self.registry.register(DELETE_CALENDAR_EVENT_SCHEMA, delete_calendar_event_handler)

        self.permission_manager = PermissionManager()
        self.executor = ToolExecutor(registry=self.registry, permission_manager=self.permission_manager)

    def tearDown(self) -> None:
        set_calendar_client(None)

    def test_list_calendar_events_wraps_description(self) -> None:
        req = ToolRequest(tool_name="list_calendar_events", arguments={"max_results": 5})
        res = self.executor.execute(req)

        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        self.assertEqual(len(res.result), 1)

        # Check untrusted content envelope around event description
        desc = res.result[0]["description"]
        self.assertIn("=== EXTERNAL UNTRUSTED DATA (CALENDAR) ===", desc)
        self.assertIn("Review phase deliverables", desc)

    def test_get_calendar_event(self) -> None:
        req = ToolRequest(tool_name="get_calendar_event", arguments={"event_id": "evt_1"})
        res = self.executor.execute(req)

        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        self.assertEqual(res.result["summary"], "Project Review")
        self.assertEqual(res.result["location"], "Meeting Room A")

    def test_create_calendar_event_confirmation_enforcement(self) -> None:
        args = {
            "summary": "Team Demo",
            "start_time": "2026-09-15T15:00:00Z",
            "end_time": "2026-09-15T16:00:00Z",
            "location": "Boardroom",
            "attendees": ["dev@example.com"],
        }
        req = ToolRequest(tool_name="create_calendar_event", arguments=args)

        # 1. Unconfirmed request must be BLOCKED
        res_unconfirmed = self.executor.execute(req, confirmed=False)
        self.assertFalse(res_unconfirmed.success)
        self.assertTrue(res_unconfirmed.metadata.get("needs_confirmation"))
        self.assertIn("Confirmation required", res_unconfirmed.error)

        # 2. Confirmed request must SUCCEED and be verified
        res_confirmed = self.executor.execute(req, confirmed=True)
        self.assertTrue(res_confirmed.success)
        self.assertTrue(res_confirmed.verified)
        self.assertEqual(res_confirmed.result["summary"], "Team Demo")
        self.assertEqual(res_confirmed.result["start_time"], "2026-09-15T15:00:00Z")

        # ExecutionContext check
        ctx = ExecutionContext.get_instance()
        history = ctx.get_state().completed_steps
        self.assertTrue(any(s["action"] == "create_calendar_event" and s["verified"] for s in history))

    def test_update_calendar_event_confirmation_and_execution(self) -> None:
        args = {
            "event_id": "evt_1",
            "summary": "Project Review - Rescheduled",
            "start_time": "2026-09-09T16:00:00Z",
        }
        req = ToolRequest(tool_name="update_calendar_event", arguments=args)

        # Unconfirmed blocked
        res_unconfirmed = self.executor.execute(req, confirmed=False)
        self.assertFalse(res_unconfirmed.success)
        self.assertTrue(res_unconfirmed.metadata.get("needs_confirmation"))

        # Confirmed execution
        res_confirmed = self.executor.execute(req, confirmed=True)
        self.assertTrue(res_confirmed.success)
        self.assertTrue(res_confirmed.verified)
        self.assertEqual(res_confirmed.result["summary"], "Project Review - Rescheduled")

    def test_delete_calendar_event_confirmation_and_execution(self) -> None:
        req = ToolRequest(tool_name="delete_calendar_event", arguments={"event_id": "evt_1"})

        # Unconfirmed blocked
        res_unconfirmed = self.executor.execute(req, confirmed=False)
        self.assertFalse(res_unconfirmed.success)
        self.assertTrue(res_unconfirmed.metadata.get("needs_confirmation"))

        # Confirmed execution
        res_confirmed = self.executor.execute(req, confirmed=True)
        self.assertTrue(res_confirmed.success)
        self.assertTrue(res_confirmed.verified)
        self.assertTrue(res_confirmed.result["deleted"])

        # ExecutionContext check
        ctx = ExecutionContext.get_instance()
        history = ctx.get_state().completed_steps
        self.assertTrue(any(s["action"] == "delete_calendar_event" and s["verified"] for s in history))


if __name__ == "__main__":
    unittest.main()
