"""Unit tests for GoogleWorkspaceClient operations with mock adapter and failure handling."""

import unittest
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock


from backend.integrations.google.client import (
    GoogleIntegrationError,
    GoogleWorkspaceClient,
)
from backend.integrations.google.models import CalendarEvent, EmailMessage


class MockGoogleAdapter:
    """Mock backend adapter simulating Google Workspace responses without external network access."""

    def __init__(self) -> None:
        self.emails: dict[str, EmailMessage] = {
            "msg_1": EmailMessage(
                id="msg_1",
                thread_id="thread_1",
                sender="alice@example.com",
                recipients=["user@example.com"],
                subject="Weekly Sync",
                snippet="Meeting notes for this week",
                body_text="Hi team,\nHere are the weekly sync notes.\nBest, Alice",
                date="2026-09-08T10:00:00Z",
                labels=["INBOX", "UNREAD"],
            )
        }
        self.events: dict[str, CalendarEvent] = {
            "evt_1": CalendarEvent(
                id="evt_1",
                summary="Project Review",
                description="Review phase deliverables",
                start_time="2026-09-09T14:00:00Z",
                end_time="2026-09-09T15:00:00Z",
                location="Meeting Room A",
                attendees=["alice@example.com", "bob@example.com"],
                status="confirmed",
            )
        }

    def search_emails(self, query: str = "", max_results: int = 10) -> list[EmailMessage]:
        return list(self.emails.values())[:max_results]

    def read_email(self, message_id: str) -> EmailMessage | None:
        return self.emails.get(message_id)

    def create_email_draft(self, to: list[str], subject: str, body: str) -> dict[str, Any]:
        return {
            "draft_id": "draft_101",
            "message_id": "msg_draft_101",
            "to": to,
            "subject": subject,
        }

    def send_email(
        self, to: list[str], subject: str, body: str, cc: list[str] | None = None, bcc: list[str] | None = None
    ) -> dict[str, Any]:
        return {
            "message_id": "sent_msg_202",
            "thread_id": "thread_202",
            "to": to,
            "subject": subject,
            "status": "SENT",
        }

    def modify_email_labels(
        self, message_id: str, add_labels: list[str] | None = None, remove_labels: list[str] | None = None
    ) -> dict[str, Any]:
        msg = self.emails.get(message_id)
        current = set(msg.labels if msg else [])
        if add_labels:
            current.update(add_labels)
        if remove_labels:
            current.difference_update(remove_labels)
        return {"message_id": message_id, "labels": list(current)}

    def list_calendar_events(
        self, time_min: str | None = None, time_max: str | None = None, max_results: int = 10
    ) -> list[CalendarEvent]:
        return list(self.events.values())[:max_results]

    def get_calendar_event(self, event_id: str) -> CalendarEvent | None:
        return self.events.get(event_id)

    def create_calendar_event(
        self,
        summary: str,
        start_time: str,
        end_time: str,
        description: str | None = None,
        location: str | None = None,
        attendees: list[str] | None = None,
        timezone_str: str = "UTC",
    ) -> CalendarEvent:
        event = CalendarEvent(
            id=f"evt_{len(self.events) + 1}",
            summary=summary,
            description=description or "",
            start_time=start_time,
            end_time=end_time,
            location=location or "",
            attendees=attendees or [],
            status="confirmed",
            timezone=timezone_str,
        )
        self.events[event.id] = event
        return event

    def update_calendar_event(self, event_id: str, updates: dict[str, Any]) -> CalendarEvent:
        event = self.events.get(event_id)
        if not event:
            raise KeyError(f"Event {event_id} not found")
        data = event.model_dump()
        data.update(updates)
        updated = CalendarEvent(**data)
        self.events[event_id] = updated
        return updated

    def delete_calendar_event(self, event_id: str) -> bool:
        return self.events.pop(event_id, None) is not None


class TestGoogleWorkspaceClient(unittest.TestCase):
    """Verifies Gmail and Calendar client methods with mock adapter."""

    def setUp(self) -> None:
        self.mock_adapter = MockGoogleAdapter()
        self.client = GoogleWorkspaceClient(mock_adapter=self.mock_adapter)

    def test_auth_status_with_mock_adapter(self) -> None:
        status = self.client.get_auth_status()
        self.assertTrue(status.authenticated)
        self.assertEqual(status.user_email, "user@example.com")
        self.assertTrue(len(status.scopes) > 0)

    def test_gmail_search_and_read(self) -> None:
        emails = self.client.search_emails(query="is:unread", max_results=5)
        self.assertEqual(len(emails), 1)
        self.assertEqual(emails[0].subject, "Weekly Sync")

        email = self.client.read_email("msg_1")
        self.assertIsNotNone(email)
        self.assertEqual(email.sender, "alice@example.com")
        self.assertIn("Hi team", email.body_text)

    def test_gmail_create_draft_and_send(self) -> None:
        draft = self.client.create_email_draft(to=["bob@example.com"], subject="Draft Test", body="Draft content")
        self.assertEqual(draft["draft_id"], "draft_101")
        self.assertEqual(draft["to"], ["bob@example.com"])

        sent = self.client.send_email(to=["carol@example.com"], subject="Hello", body="Sent content")
        self.assertEqual(sent["status"], "SENT")
        self.assertEqual(sent["message_id"], "sent_msg_202")

    def test_gmail_modify_labels(self) -> None:
        res = self.client.modify_email_labels("msg_1", add_labels=["STARRED"], remove_labels=["UNREAD"])
        self.assertIn("STARRED", res["labels"])
        self.assertNotIn("UNREAD", res["labels"])

    def test_calendar_crud(self) -> None:
        # List
        events = self.client.list_calendar_events()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].summary, "Project Review")

        # Get
        evt = self.client.get_calendar_event("evt_1")
        self.assertIsNotNone(evt)
        self.assertEqual(evt.location, "Meeting Room A")

        # Create
        created = self.client.create_calendar_event(
            summary="Architecture Planning",
            start_time="2026-09-12T10:00:00Z",
            end_time="2026-09-12T11:00:00Z",
            description="Discuss Phase 7",
            location="Virtual",
            attendees=["team@example.com"],
        )
        self.assertEqual(created.summary, "Architecture Planning")
        self.assertEqual(len(self.client.list_calendar_events()), 2)

        # Update
        updated = self.client.update_calendar_event(created.id, {"summary": "Architecture Planning v2"})
        self.assertEqual(updated.summary, "Architecture Planning v2")

        # Delete
        deleted = self.client.delete_calendar_event(created.id)
        self.assertTrue(deleted)
        self.assertIsNone(self.client.get_calendar_event(created.id))

    def test_unauthenticated_client_without_mock_adapter_raises_error(self) -> None:
        # Fake non-existent token file
        client_no_auth = GoogleWorkspaceClient(
            token_path=Path("non_existent_token_file_xyz.json")
        )
        status = client_no_auth.get_auth_status()
        self.assertFalse(status.authenticated)

        with self.assertRaises(GoogleIntegrationError):
            client_no_auth.search_emails("query")


if __name__ == "__main__":
    unittest.main()
