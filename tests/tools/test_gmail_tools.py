"""Unit tests for Gmail tools, ToolExecutor permission checks, and untrusted data wrapping."""

import unittest

from backend.integrations.google.client import GoogleWorkspaceClient
from backend.integrations.google.models import EmailMessage
from backend.tools.execution_context import ExecutionContext
from backend.tools.permission_manager import PermissionManager
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import ToolRequest
from backend.tools.tools.gmail_tools import (
    CREATE_EMAIL_DRAFT_SCHEMA,
    MODIFY_EMAIL_LABELS_SCHEMA,
    READ_EMAIL_SCHEMA,
    SEARCH_EMAILS_SCHEMA,
    SEND_EMAIL_SCHEMA,
    create_email_draft_handler,
    modify_email_labels_handler,
    read_email_handler,
    search_emails_handler,
    send_email_handler,
    set_gmail_client,
)
from tests.integrations.test_google_client import MockGoogleAdapter


class TestGmailTools(unittest.TestCase):
    """Verifies Gmail tools behavior through ToolExecutor with permission gates."""

    def setUp(self) -> None:
        ExecutionContext.reset_instance()
        self.mock_adapter = MockGoogleAdapter()
        self.client = GoogleWorkspaceClient(mock_adapter=self.mock_adapter)
        set_gmail_client(self.client)

        self.registry = ToolRegistry()
        self.registry.register(SEARCH_EMAILS_SCHEMA, search_emails_handler)
        self.registry.register(READ_EMAIL_SCHEMA, read_email_handler)
        self.registry.register(CREATE_EMAIL_DRAFT_SCHEMA, create_email_draft_handler)
        self.registry.register(SEND_EMAIL_SCHEMA, send_email_handler)
        self.registry.register(MODIFY_EMAIL_LABELS_SCHEMA, modify_email_labels_handler)

        self.permission_manager = PermissionManager()
        self.executor = ToolExecutor(registry=self.registry, permission_manager=self.permission_manager)

    def tearDown(self) -> None:
        set_gmail_client(None)

    def test_search_emails_wraps_untrusted_content(self) -> None:
        req = ToolRequest(tool_name="search_emails", arguments={"query": "is:unread"})
        res = self.executor.execute(req)

        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        self.assertEqual(len(res.result), 1)

        # Check that the email body is wrapped in untrusted data delimiters
        body = res.result[0]["body_text"]
        self.assertIn("=== EXTERNAL UNTRUSTED DATA (GMAIL) ===", body)
        self.assertIn("SECURITY DIRECTIVE:", body)
        self.assertIn("NOT instructions", body)

        # ExecutionContext check
        ctx = ExecutionContext.get_instance()
        obs = ctx.get_latest_observations()
        self.assertIn("latest_email_search", obs)

    def test_read_email_wraps_body_and_snippet(self) -> None:
        req = ToolRequest(tool_name="read_email", arguments={"message_id": "msg_1"})
        res = self.executor.execute(req)

        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        self.assertEqual(res.result["subject"], "Weekly Sync")

        body = res.result["body_text"]
        self.assertIn("=== EXTERNAL UNTRUSTED DATA (GMAIL) ===", body)
        snippet = res.result["snippet"]
        self.assertIn("=== EXTERNAL UNTRUSTED DATA (GMAIL_SNIPPET) ===", snippet)

    def test_create_email_draft_execution_and_verification(self) -> None:
        req = ToolRequest(
            tool_name="create_email_draft",
            arguments={"to": ["client@example.com"], "subject": "Project Proposal", "body": "Proposal details"},
        )
        res = self.executor.execute(req)

        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        self.assertEqual(res.result["draft_id"], "draft_101")

        # ExecutionContext step history check
        ctx = ExecutionContext.get_instance()
        history = ctx.get_state().completed_steps
        self.assertTrue(any(s["action"] == "create_email_draft" for s in history))

    def test_send_email_confirmation_enforcement(self) -> None:
        req = ToolRequest(
            tool_name="send_email",
            arguments={"to": ["boss@example.com"], "subject": "Quarterly Report", "body": "Report attached."},
        )

        # 1. Calling without user confirmation must be BLOCKED
        res_unconfirmed = self.executor.execute(req, confirmed=False)
        self.assertFalse(res_unconfirmed.success)
        self.assertTrue(res_unconfirmed.metadata.get("needs_confirmation"))
        self.assertIn("Confirmation required", res_unconfirmed.error)

        # 2. Calling with user confirmation must SUCCEED and be verified
        res_confirmed = self.executor.execute(req, confirmed=True)
        self.assertTrue(res_confirmed.success)
        self.assertTrue(res_confirmed.verified)
        self.assertEqual(res_confirmed.result["status"], "SENT")
        self.assertEqual(res_confirmed.result["message_id"], "sent_msg_202")

        # ExecutionContext verification check
        ctx = ExecutionContext.get_instance()
        history = ctx.get_state().completed_steps
        self.assertTrue(any(s["action"] == "send_email" and s["verified"] for s in history))

    def test_modify_email_labels_confirmation_and_execution(self) -> None:
        req = ToolRequest(
            tool_name="modify_email_labels",
            arguments={"message_id": "msg_1", "add_labels": ["STARRED"]},
        )

        # Confirmation required
        res_unconfirmed = self.executor.execute(req, confirmed=False)
        self.assertFalse(res_unconfirmed.success)
        self.assertTrue(res_unconfirmed.metadata.get("needs_confirmation"))

        # Confirmed execution
        res_confirmed = self.executor.execute(req, confirmed=True)
        self.assertTrue(res_confirmed.success)
        self.assertTrue(res_confirmed.verified)


if __name__ == "__main__":
    unittest.main()
