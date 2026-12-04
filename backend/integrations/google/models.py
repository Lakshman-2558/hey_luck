"""Pydantic data models for Gmail and Google Calendar integration."""

from __future__ import annotations

from typing import Any
from pydantic import BaseModel, Field


class EmailMessage(BaseModel):
    """Structured representation of a Gmail message."""

    id: str = Field(..., description="Unique Gmail message ID")
    thread_id: str = Field(default="", description="Conversation thread identifier")
    sender: str = Field(default="", description="Sender email and display name")
    recipients: list[str] = Field(default_factory=list, description="List of recipient email addresses")
    cc: list[str] = Field(default_factory=list, description="Carbon copy recipients")
    bcc: list[str] = Field(default_factory=list, description="Blind carbon copy recipients")
    subject: str = Field(default="", description="Email subject line")
    snippet: str = Field(default="", description="Short preview snippet")
    body_text: str = Field(default="", description="Extracted plain text body")
    date: str = Field(default="", description="Sent/received timestamp string")
    labels: list[str] = Field(default_factory=list, description="Labels applied to the message")
    has_attachments: bool = Field(default=False, description="Whether message contains file attachments")


class CalendarEvent(BaseModel):
    """Structured representation of a Google Calendar event."""

    id: str = Field(..., description="Unique Google Calendar event ID")
    summary: str = Field(default="", description="Event title or summary")
    description: str = Field(default="", description="Detailed event description")
    start_time: str = Field(default="", description="Start ISO 8601 datetime or date")
    end_time: str = Field(default="", description="End ISO 8601 datetime or date")
    location: str = Field(default="", description="Event location or meeting link")
    attendees: list[str] = Field(default_factory=list, description="Attendee email addresses")
    status: str = Field(default="confirmed", description="Status: confirmed, tentative, or cancelled")
    timezone: str = Field(default="UTC", description="Timezone identifier")
    html_link: str = Field(default="", description="Web link to Google Calendar UI")


class GoogleAuthStatus(BaseModel):
    """Status record of Google OAuth authentication and permissions."""

    authenticated: bool = Field(..., description="Whether valid OAuth credentials exist")
    user_email: str | None = Field(default=None, description="Primary Google user email if authorized")
    scopes: list[str] = Field(default_factory=list, description="Authorized OAuth scopes")
    token_expiry: str | None = Field(default=None, description="ISO expiry timestamp of current token")
