"""Google Workspace client for Gmail and Calendar with least-privilege OAuth and mockable backends."""

from __future__ import annotations

import base64
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any, Protocol

from backend.core.config import PROJECT_ROOT
from backend.core.logging import get_logger
from backend.integrations.google.models import CalendarEvent, EmailMessage, GoogleAuthStatus
from backend.integrations.google.security import sanitize_google_error

logger = get_logger(__name__)

DEFAULT_TOKEN_PATH = PROJECT_ROOT / "data" / "auth" / "google_token.json"
DEFAULT_CREDENTIALS_PATH = PROJECT_ROOT / "data" / "auth" / "credentials.json"

SCOPES: list[str] = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/calendar.events",
]


class GoogleIntegrationError(Exception):
    """Raised when Google API or authentication operation fails."""
    pass


class GoogleWorkspaceClient:
    """Provides bounded, verified access to Gmail and Google Calendar.
    
    Decoupled from AI prompts; never exposes credentials to LLMs.
    """

    def __init__(
        self,
        token_path: Path | None = None,
        credentials_path: Path | None = None,
        mock_adapter: Any = None,
    ) -> None:
        self.token_path = token_path or DEFAULT_TOKEN_PATH
        self.credentials_path = credentials_path or DEFAULT_CREDENTIALS_PATH
        self.mock_adapter = mock_adapter
        self._gmail_service: Any = None
        self._calendar_service: Any = None

    def get_auth_status(self) -> GoogleAuthStatus:
        """Inspects whether client is authenticated with valid credentials."""
        if self.mock_adapter:
            return GoogleAuthStatus(
                authenticated=True,
                user_email="user@example.com",
                scopes=SCOPES,
            )

        if not self.token_path.exists():
            return GoogleAuthStatus(authenticated=False)

        try:
            from google.oauth2.credentials import Credentials  # type: ignore
            creds = Credentials.from_authorized_user_file(str(self.token_path), SCOPES)
            is_valid = creds.valid if creds else False
            expiry = creds.expiry.isoformat() if getattr(creds, "expiry", None) else None
            return GoogleAuthStatus(
                authenticated=is_valid,
                scopes=list(creds.scopes) if creds.scopes else [],
                token_expiry=expiry,
            )
        except Exception as e:
            logger.warning("[GOOGLE] Auth inspection failed: %s", sanitize_google_error(e))
            return GoogleAuthStatus(authenticated=False)

    def _ensure_services(self) -> None:
        """Initializes API service handles if not using mock adapter."""
        if self.mock_adapter:
            return

        if self._gmail_service and self._calendar_service:
            return

        if not self.token_path.exists():
            raise GoogleIntegrationError("Google authentication required. No token file found.")

        try:
            from google.oauth2.credentials import Credentials  # type: ignore
            from googleapiclient.discovery import build  # type: ignore

            creds = Credentials.from_authorized_user_file(str(self.token_path), SCOPES)
            if not creds.valid:
                if creds.expired and creds.refresh_token:
                    from google.auth.transport.requests import Request  # type: ignore
                    creds.refresh(Request())
                    self.token_path.parent.mkdir(parents=True, exist_ok=True)
                    with open(self.token_path, "w", encoding="utf-8") as token_file:
                        token_file.write(creds.to_json())
                else:
                    raise GoogleIntegrationError("OAuth credentials expired or invalid.")

            self._gmail_service = build("gmail", "v1", credentials=creds, cache_discovery=False)
            self._calendar_service = build("calendar", "v3", credentials=creds, cache_discovery=False)
        except Exception as e:
            clean_err = sanitize_google_error(e)
            logger.error("[GOOGLE] Service initialization error: %s", clean_err)
            raise GoogleIntegrationError(f"Failed to initialize Google client: {clean_err}") from None

    # -------------------------------------------------------------------------
    # GMAIL OPERATIONS
    # -------------------------------------------------------------------------

    def search_emails(self, query: str = "", max_results: int = 10) -> list[EmailMessage]:
        """Searches user emails matching a query string."""
        if self.mock_adapter:
            return self.mock_adapter.search_emails(query=query, max_results=max_results)

        self._ensure_services()
        try:
            results = (
                self._gmail_service.users()
                .messages()
                .list(userId="me", q=query, maxResults=max_results)
                .execute()
            )
            messages = results.get("messages", [])
            parsed_list: list[EmailMessage] = []
            for m in messages:
                msg_obj = self.read_email(m["id"])
                if msg_obj:
                    parsed_list.append(msg_obj)
            return parsed_list
        except Exception as e:
            clean_err = sanitize_google_error(e)
            raise GoogleIntegrationError(f"Search emails failed: {clean_err}") from None

    def read_email(self, message_id: str) -> EmailMessage | None:
        """Fetches and parses a single email message by ID."""
        if self.mock_adapter:
            return self.mock_adapter.read_email(message_id)

        self._ensure_services()
        try:
            raw = (
                self._gmail_service.users()
                .messages()
                .get(userId="me", id=message_id, format="full")
                .execute()
            )
            return self._parse_raw_message(raw)
        except Exception as e:
            clean_err = sanitize_google_error(e)
            raise GoogleIntegrationError(f"Read email '{message_id}' failed: {clean_err}") from None

    def create_email_draft(self, to: list[str], subject: str, body: str) -> dict[str, Any]:
        """Creates an email draft in the user's Gmail box."""
        if self.mock_adapter:
            return self.mock_adapter.create_email_draft(to=to, subject=subject, body=body)

        self._ensure_services()
        try:
            msg = MIMEText(body)
            msg["to"] = ", ".join(to)
            msg["subject"] = subject
            raw_encoded = base64.urlsafe_b64encode(msg.as_bytes()).decode()

            draft = (
                self._gmail_service.users()
                .drafts()
                .create(userId="me", body={"message": {"raw": raw_encoded}})
                .execute()
            )
            return {
                "draft_id": draft.get("id"),
                "message_id": draft.get("message", {}).get("id"),
                "to": to,
                "subject": subject,
            }
        except Exception as e:
            clean_err = sanitize_google_error(e)
            raise GoogleIntegrationError(f"Create email draft failed: {clean_err}") from None

    def send_email(
        self,
        to: list[str],
        subject: str,
        body: str,
        cc: list[str] | None = None,
        bcc: list[str] | None = None,
    ) -> dict[str, Any]:
        """Sends an email message via Gmail."""
        if self.mock_adapter:
            return self.mock_adapter.send_email(to=to, subject=subject, body=body, cc=cc, bcc=bcc)

        self._ensure_services()
        try:
            msg = MIMEText(body)
            msg["to"] = ", ".join(to)
            msg["subject"] = subject
            if cc:
                msg["cc"] = ", ".join(cc)
            if bcc:
                msg["bcc"] = ", ".join(bcc)

            raw_encoded = base64.urlsafe_b64encode(msg.as_bytes()).decode()
            sent = (
                self._gmail_service.users()
                .messages()
                .send(userId="me", body={"raw": raw_encoded})
                .execute()
            )
            return {
                "message_id": sent.get("id"),
                "thread_id": sent.get("threadId"),
                "to": to,
                "subject": subject,
                "status": "SENT",
            }
        except Exception as e:
            clean_err = sanitize_google_error(e)
            raise GoogleIntegrationError(f"Send email failed: {clean_err}") from None

    def modify_email_labels(
        self,
        message_id: str,
        add_labels: list[str] | None = None,
        remove_labels: list[str] | None = None,
    ) -> dict[str, Any]:
        """Adds or removes labels from an email (e.g. archiving or starring)."""
        if self.mock_adapter:
            return self.mock_adapter.modify_email_labels(
                message_id=message_id, add_labels=add_labels, remove_labels=remove_labels
            )

        self._ensure_services()
        try:
            body = {
                "addLabelIds": add_labels or [],
                "removeLabelIds": remove_labels or [],
            }
            res = (
                self._gmail_service.users()
                .messages()
                .modify(userId="me", id=message_id, body=body)
                .execute()
            )
            return {
                "message_id": res.get("id"),
                "labels": res.get("labelIds", []),
            }
        except Exception as e:
            clean_err = sanitize_google_error(e)
            raise GoogleIntegrationError(f"Modify labels on email '{message_id}' failed: {clean_err}") from None

    def _parse_raw_message(self, raw: dict[str, Any]) -> EmailMessage:
        """Extracts structured headers and plain body from raw Gmail API response."""
        payload = raw.get("payload", {})
        headers_list = payload.get("headers", [])
        headers = {h["name"].lower(): h["value"] for h in headers_list}

        sender = headers.get("from", "")
        recipients = [r.strip() for r in headers.get("to", "").split(",") if r.strip()]
        cc = [c.strip() for c in headers.get("cc", "").split(",") if c.strip()]
        bcc = [b.strip() for b in headers.get("bcc", "").split(",") if b.strip()]
        subject = headers.get("subject", "(No Subject)")
        date = headers.get("date", "")

        body_text = self._extract_body(payload)

        return EmailMessage(
            id=raw.get("id", ""),
            thread_id=raw.get("threadId", ""),
            sender=sender,
            recipients=recipients,
            cc=cc,
            bcc=bcc,
            subject=subject,
            snippet=raw.get("snippet", ""),
            body_text=body_text,
            date=date,
            labels=raw.get("labelIds", []),
            has_attachments=any(part.get("filename") for part in payload.get("parts", [])),
        )

    def _extract_body(self, payload: dict[str, Any]) -> str:
        """Recursively parses payload parts to find plain text body."""
        mime_type = payload.get("mimeType", "")
        if mime_type == "text/plain":
            data = payload.get("body", {}).get("data", "")
            if data:
                return base64.urlsafe_b64decode(data.encode()).decode(errors="replace")

        parts = payload.get("parts", [])
        for part in parts:
            extracted = self._extract_body(part)
            if extracted:
                return extracted
        return ""

    # -------------------------------------------------------------------------
    # CALENDAR OPERATIONS
    # -------------------------------------------------------------------------

    def list_calendar_events(
        self,
        time_min: str | None = None,
        time_max: str | None = None,
        max_results: int = 10,
    ) -> list[CalendarEvent]:
        """Lists events within an optional time range."""
        if self.mock_adapter:
            return self.mock_adapter.list_calendar_events(
                time_min=time_min, time_max=time_max, max_results=max_results
            )

        self._ensure_services()
        try:
            kwargs: dict[str, Any] = {
                "calendarId": "primary",
                "maxResults": max_results,
                "singleEvents": True,
                "orderBy": "startTime",
            }
            if time_min:
                kwargs["timeMin"] = time_min
            if time_max:
                kwargs["timeMax"] = time_max

            events_result = self._calendar_service.events().list(**kwargs).execute()
            items = events_result.get("items", [])
            return [self._parse_raw_event(e) for e in items]
        except Exception as e:
            clean_err = sanitize_google_error(e)
            raise GoogleIntegrationError(f"List calendar events failed: {clean_err}") from None

    def get_calendar_event(self, event_id: str) -> CalendarEvent | None:
        """Retrieves a specific calendar event by ID."""
        if self.mock_adapter:
            return self.mock_adapter.get_calendar_event(event_id)

        self._ensure_services()
        try:
            raw = (
                self._calendar_service.events()
                .get(calendarId="primary", eventId=event_id)
                .execute()
            )
            return self._parse_raw_event(raw)
        except Exception as e:
            clean_err = sanitize_google_error(e)
            raise GoogleIntegrationError(f"Get calendar event '{event_id}' failed: {clean_err}") from None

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
        """Creates a new event on primary Google Calendar."""
        if self.mock_adapter:
            return self.mock_adapter.create_calendar_event(
                summary=summary,
                start_time=start_time,
                end_time=end_time,
                description=description,
                location=location,
                attendees=attendees,
                timezone_str=timezone_str,
            )

        self._ensure_services()
        try:
            event_body: dict[str, Any] = {
                "summary": summary,
                "description": description or "",
                "location": location or "",
                "start": {"dateTime": start_time, "timeZone": timezone_str},
                "end": {"dateTime": end_time, "timeZone": timezone_str},
            }
            if attendees:
                event_body["attendees"] = [{"email": a} for a in attendees]

            created = (
                self._calendar_service.events()
                .insert(calendarId="primary", body=event_body)
                .execute()
            )
            return self._parse_raw_event(created)
        except Exception as e:
            clean_err = sanitize_google_error(e)
            raise GoogleIntegrationError(f"Create calendar event failed: {clean_err}") from None

    def update_calendar_event(self, event_id: str, updates: dict[str, Any]) -> CalendarEvent:
        """Updates fields of an existing calendar event."""
        if self.mock_adapter:
            return self.mock_adapter.update_calendar_event(event_id, updates)

        self._ensure_services()
        try:
            current = (
                self._calendar_service.events()
                .get(calendarId="primary", eventId=event_id)
                .execute()
            )
            if "summary" in updates:
                current["summary"] = updates["summary"]
            if "description" in updates:
                current["description"] = updates["description"]
            if "location" in updates:
                current["location"] = updates["location"]
            if "start_time" in updates:
                tz = updates.get("timezone", current.get("start", {}).get("timeZone", "UTC"))
                current["start"] = {"dateTime": updates["start_time"], "timeZone": tz}
            if "end_time" in updates:
                tz = updates.get("timezone", current.get("end", {}).get("timeZone", "UTC"))
                current["end"] = {"dateTime": updates["end_time"], "timeZone": tz}
            if "attendees" in updates:
                current["attendees"] = [{"email": a} for a in updates["attendees"]]

            updated = (
                self._calendar_service.events()
                .update(calendarId="primary", eventId=event_id, body=current)
                .execute()
            )
            return self._parse_raw_event(updated)
        except Exception as e:
            clean_err = sanitize_google_error(e)
            raise GoogleIntegrationError(f"Update calendar event '{event_id}' failed: {clean_err}") from None

    def delete_calendar_event(self, event_id: str) -> bool:
        """Deletes a calendar event by ID."""
        if self.mock_adapter:
            return self.mock_adapter.delete_calendar_event(event_id)

        self._ensure_services()
        try:
            self._calendar_service.events().delete(
                calendarId="primary", eventId=event_id
            ).execute()
            return True
        except Exception as e:
            clean_err = sanitize_google_error(e)
            raise GoogleIntegrationError(f"Delete calendar event '{event_id}' failed: {clean_err}") from None

    def _parse_raw_event(self, raw: dict[str, Any]) -> CalendarEvent:
        """Converts raw Google Calendar API JSON into a CalendarEvent model."""
        start = raw.get("start", {})
        end = raw.get("end", {})
        start_time = start.get("dateTime") or start.get("date") or ""
        end_time = end.get("dateTime") or end.get("date") or ""
        tz = start.get("timeZone") or "UTC"

        attendees = [
            a.get("email", "") for a in raw.get("attendees", []) if a.get("email")
        ]

        return CalendarEvent(
            id=raw.get("id", ""),
            summary=raw.get("summary", ""),
            description=raw.get("description", ""),
            start_time=start_time,
            end_time=end_time,
            location=raw.get("location", ""),
            attendees=attendees,
            status=raw.get("status", "confirmed"),
            timezone=tz,
            html_link=raw.get("htmlLink", ""),
        )
