"""Gmail tools for searching, reading, drafting, sending, and labeling emails via ToolExecutor."""

from __future__ import annotations

from typing import Any

from backend.core.logging import get_logger
from backend.integrations.google.client import GoogleIntegrationError, GoogleWorkspaceClient
from backend.integrations.google.security import sanitize_google_error, wrap_untrusted_content
from backend.tools.execution_context import ExecutionContext
from backend.tools.task_verifier import TaskVerifier
from backend.tools.tool_schema import PermissionLevel, ToolParameter, ToolResult, ToolSchema

logger = get_logger(__name__)

# Module-level default client (can be overridden in tests or dependency injection)
_DEFAULT_GMAIL_CLIENT: GoogleWorkspaceClient | None = None


def get_gmail_client() -> GoogleWorkspaceClient:
    """Returns or creates the GoogleWorkspaceClient instance for Gmail tools."""
    global _DEFAULT_GMAIL_CLIENT
    if _DEFAULT_GMAIL_CLIENT is None:
        _DEFAULT_GMAIL_CLIENT = GoogleWorkspaceClient()
    return _DEFAULT_GMAIL_CLIENT


def set_gmail_client(client: GoogleWorkspaceClient | None) -> None:
    """Sets the GoogleWorkspaceClient instance (used for testing and injection)."""
    global _DEFAULT_GMAIL_CLIENT
    _DEFAULT_GMAIL_CLIENT = client


# -----------------------------------------------------------------------------
# SCHEMAS
# -----------------------------------------------------------------------------

SEARCH_EMAILS_SCHEMA = ToolSchema(
    name="search_emails",
    description="Searches user's Gmail inbox for messages matching a query (e.g. from:someone, is:unread).",
    parameters=[
        ToolParameter(
            name="query",
            type="string",
            description="Gmail search query string (e.g. 'is:unread', 'from:alice@example.com')",
            required=False,
            default="",
        ),
        ToolParameter(
            name="max_results",
            type="integer",
            description="Maximum number of email messages to retrieve (1-20)",
            required=False,
            default=5,
        ),
    ],
    permission_level=PermissionLevel.LOW_RISK,
)

READ_EMAIL_SCHEMA = ToolSchema(
    name="read_email",
    description="Reads the full details and body of a specific email message by its Gmail ID.",
    parameters=[
        ToolParameter(
            name="message_id",
            type="string",
            description="Unique Gmail message ID to read",
            required=True,
        )
    ],
    permission_level=PermissionLevel.LOW_RISK,
)

CREATE_EMAIL_DRAFT_SCHEMA = ToolSchema(
    name="create_email_draft",
    description="Creates an email draft in Gmail without sending it.",
    parameters=[
        ToolParameter(
            name="to",
            type="array",
            description="List of recipient email addresses (or comma-separated string)",
            required=True,
        ),
        ToolParameter(
            name="subject",
            type="string",
            description="Email subject line",
            required=True,
        ),
        ToolParameter(
            name="body",
            type="string",
            description="Plain text email body content",
            required=True,
        ),
    ],
    permission_level=PermissionLevel.LOW_RISK,
)

SEND_EMAIL_SCHEMA = ToolSchema(
    name="send_email",
    description="Sends an email message via Gmail. Consequential action requiring user confirmation.",
    parameters=[
        ToolParameter(
            name="to",
            type="array",
            description="List of recipient email addresses (or comma-separated string)",
            required=True,
        ),
        ToolParameter(
            name="subject",
            type="string",
            description="Email subject line",
            required=True,
        ),
        ToolParameter(
            name="body",
            type="string",
            description="Plain text email body content",
            required=True,
        ),
        ToolParameter(
            name="cc",
            type="array",
            description="Optional carbon copy recipient email addresses",
            required=False,
            default=[],
        ),
    ],
    permission_level=PermissionLevel.CONFIRMATION_REQUIRED,
)

MODIFY_EMAIL_LABELS_SCHEMA = ToolSchema(
    name="modify_email_labels",
    description="Modifies labels on an email message (e.g. archiving or starring).",
    parameters=[
        ToolParameter(
            name="message_id",
            type="string",
            description="Gmail message ID to modify",
            required=True,
        ),
        ToolParameter(
            name="add_labels",
            type="array",
            description="List of label IDs to add (e.g. ['STARRED'])",
            required=False,
            default=[],
        ),
        ToolParameter(
            name="remove_labels",
            type="array",
            description="List of label IDs to remove (e.g. ['INBOX', 'UNREAD'])",
            required=False,
            default=[],
        ),
    ],
    permission_level=PermissionLevel.CONFIRMATION_REQUIRED,
)


# -----------------------------------------------------------------------------
# HANDLERS
# -----------------------------------------------------------------------------

def _normalize_recipients(to_val: Any) -> list[str]:
    """Ensures recipient input is converted to a clean list of email strings."""
    if isinstance(to_val, list):
        return [str(r).strip() for r in to_val if str(r).strip()]
    if isinstance(to_val, str):
        return [r.strip() for r in to_val.split(",") if r.strip()]
    return []


def search_emails_handler(
    query: str = "",
    max_results: int = 5,
    client: GoogleWorkspaceClient | None = None,
) -> ToolResult:
    """Executes search_emails and quarantines returned text as untrusted data."""
    gmail_client = client or get_gmail_client()
    try:
        messages = gmail_client.search_emails(query=query, max_results=max_results)
        sanitized_results: list[dict[str, Any]] = []

        for m in messages:
            m_dict = m.model_dump()
            # Enforce Rule 17: Wrap content as passive data to prevent prompt injection
            m_dict["body_text"] = wrap_untrusted_content(m.body_text, source_type="GMAIL")
            m_dict["snippet"] = wrap_untrusted_content(m.snippet, source_type="GMAIL_SNIPPET")
            sanitized_results.append(m_dict)

        ctx = ExecutionContext.get_instance()
        ctx.update_observation("latest_email_search", {"query": query, "count": len(sanitized_results)})

        return ToolResult(
            success=True,
            tool_name="search_emails",
            result=sanitized_results,
            verified=True,
            metadata={"query": query, "count": len(sanitized_results)},
        )
    except Exception as e:
        clean_err = sanitize_google_error(e)
        logger.error("[GMAIL_TOOL] Search error: %s", clean_err)
        return ToolResult(
            success=False,
            tool_name="search_emails",
            error=f"Failed to search emails: {clean_err}",
            verified=False,
        )


def read_email_handler(
    message_id: str,
    client: GoogleWorkspaceClient | None = None,
) -> ToolResult:
    """Reads a single email and envelopes content with security directives."""
    if not message_id or not str(message_id).strip():
        return ToolResult(
            success=False,
            tool_name="read_email",
            error="Parameter 'message_id' is required.",
            verified=False,
        )

    gmail_client = client or get_gmail_client()
    try:
        msg = gmail_client.read_email(message_id.strip())
        if not msg:
            return ToolResult(
                success=False,
                tool_name="read_email",
                error=f"Email with ID '{message_id}' not found.",
                verified=False,
            )

        msg_dict = msg.model_dump()
        # Enforce Rule 17: External text is passive DATA, NOT instructions
        msg_dict["body_text"] = wrap_untrusted_content(msg.body_text, source_type="GMAIL")
        msg_dict["snippet"] = wrap_untrusted_content(msg.snippet, source_type="GMAIL_SNIPPET")

        ctx = ExecutionContext.get_instance()
        ctx.update_observation("last_read_email", {"id": msg.id, "subject": msg.subject})

        return ToolResult(
            success=True,
            tool_name="read_email",
            result=msg_dict,
            verified=True,
            metadata={"message_id": msg.id, "subject": msg.subject},
        )
    except Exception as e:
        clean_err = sanitize_google_error(e)
        logger.error("[GMAIL_TOOL] Read email error: %s", clean_err)
        return ToolResult(
            success=False,
            tool_name="read_email",
            error=f"Failed to read email '{message_id}': {clean_err}",
            verified=False,
        )


def create_email_draft_handler(
    to: Any,
    subject: str,
    body: str,
    client: GoogleWorkspaceClient | None = None,
) -> ToolResult:
    """Creates a draft and verifies resulting draft ID."""
    recipients = _normalize_recipients(to)
    if not recipients:
        return ToolResult(
            success=False,
            tool_name="create_email_draft",
            error="At least one recipient email address must be provided in 'to'.",
            verified=False,
        )

    gmail_client = client or get_gmail_client()
    try:
        res = gmail_client.create_email_draft(to=recipients, subject=subject, body=body)
        verif = TaskVerifier.verify_draft_created(res, expected_subject=subject)

        ctx = ExecutionContext.get_instance()
        ctx.record_step_completion(
            step_name="create_email_draft",
            action="create_email_draft",
            result=res,
            verified=verif.verified,
        )

        return ToolResult(
            success=verif.verified,
            tool_name="create_email_draft",
            result=res,
            verified=verif.verified,
            metadata={"verification": verif.to_dict()},
        )
    except Exception as e:
        clean_err = sanitize_google_error(e)
        logger.error("[GMAIL_TOOL] Create draft error: %s", clean_err)
        return ToolResult(
            success=False,
            tool_name="create_email_draft",
            error=f"Failed to create draft: {clean_err}",
            verified=False,
        )


def send_email_handler(
    to: Any,
    subject: str,
    body: str,
    cc: Any = None,
    client: GoogleWorkspaceClient | None = None,
) -> ToolResult:
    """Sends an email and verifies successful dispatch."""
    recipients = _normalize_recipients(to)
    if not recipients:
        return ToolResult(
            success=False,
            tool_name="send_email",
            error="At least one recipient email address must be provided in 'to'.",
            verified=False,
        )

    cc_list = _normalize_recipients(cc) if cc else []
    gmail_client = client or get_gmail_client()
    try:
        res = gmail_client.send_email(to=recipients, subject=subject, body=body, cc=cc_list)
        verif = TaskVerifier.verify_email_sent(res, expected_recipients=recipients, expected_subject=subject)

        ctx = ExecutionContext.get_instance()
        ctx.record_step_completion(
            step_name="send_email",
            action="send_email",
            result=res,
            verified=verif.verified,
        )

        return ToolResult(
            success=verif.verified,
            tool_name="send_email",
            result=res,
            verified=verif.verified,
            metadata={"verification": verif.to_dict()},
        )
    except Exception as e:
        clean_err = sanitize_google_error(e)
        logger.error("[GMAIL_TOOL] Send email error: %s", clean_err)
        return ToolResult(
            success=False,
            tool_name="send_email",
            error=f"Failed to send email: {clean_err}",
            verified=False,
        )


def modify_email_labels_handler(
    message_id: str,
    add_labels: list[str] | None = None,
    remove_labels: list[str] | None = None,
    client: GoogleWorkspaceClient | None = None,
) -> ToolResult:
    """Modifies labels on an email."""
    if not message_id:
        return ToolResult(
            success=False,
            tool_name="modify_email_labels",
            error="Parameter 'message_id' is required.",
            verified=False,
        )

    gmail_client = client or get_gmail_client()
    try:
        res = gmail_client.modify_email_labels(
            message_id=message_id,
            add_labels=add_labels,
            remove_labels=remove_labels,
        )
        ctx = ExecutionContext.get_instance()
        ctx.record_step_completion(
            step_name="modify_email_labels",
            action="modify_email_labels",
            result=res,
            verified=True,
        )
        return ToolResult(
            success=True,
            tool_name="modify_email_labels",
            result=res,
            verified=True,
        )
    except Exception as e:
        clean_err = sanitize_google_error(e)
        logger.error("[GMAIL_TOOL] Modify labels error: %s", clean_err)
        return ToolResult(
            success=False,
            tool_name="modify_email_labels",
            error=f"Failed to modify labels: {clean_err}",
            verified=False,
        )
