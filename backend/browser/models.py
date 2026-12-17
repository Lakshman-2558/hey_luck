"""Persistent Browser Session and Goal-Driven Task State models."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class BrowserTaskStatus(str, Enum):
    """Lifecycle states of a persistent goal-driven browser task."""

    IDLE = "idle"
    PLANNING = "planning"
    EXECUTING = "executing"
    WAITING_FOR_USER = "waiting_for_user"
    WAITING_CONFIRMATION = "waiting_confirmation"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    BLOCKED = "blocked"


class BrowserConnectionState(str, Enum):
    """Explicit connection and control lifecycle for user-authorized browser attachment."""

    DISCONNECTED = "disconnected"
    DETECTING_BROWSER = "detecting_browser"
    AWAITING_AUTHORIZATION = "awaiting_authorization"
    CONNECTED = "connected"
    TAB_SELECTED = "tab_selected"
    CONTROLLING = "controlling"
    PAUSED = "paused"
    RECONNECTING = "reconnecting"
    DISCONNECTED_AFTER_FAILURE = "disconnected_after_failure"


class BrowserConnectionMode(str, Enum):
    """Explicit browser connection mode chosen or authorized by the user."""

    USER_EDGE_EXTENSION = "user_edge_extension"
    USER_EDGE_CDP = "user_edge_cdp"
    MANAGED_PROFILE = "managed_profile"


class BrowserTabInfo(BaseModel):
    """Safe metadata about an open browser tab (no cookies/tokens exposed)."""

    tab_id: str
    url: str = "about:blank"
    title: str = ""
    is_active: bool = False
    created_at: str = Field(default_factory=_utc_now_iso)


class PageElementInfo(BaseModel):
    """Semantic representation of an interactive element on the current page."""

    ref: str  # e.g. "e1", "e2"
    role: str = "element"
    name: str = ""
    text: str = ""
    placeholder: str = ""
    value: str = ""
    href: str = ""
    container_text: str = ""
    disabled: bool = False
    tag: str = ""
    checked: bool | None = None
    element_id: str = ""
    test_id: str = ""
    fingerprint: str = ""
    observation_id: str = ""
    rect: dict[str, float] = Field(default_factory=dict)


class SearchResultItem(BaseModel):
    """Structured search result or selectable option preserved across turns."""

    index: int  # 1-based ordinal index
    title: str
    subtitle: str = ""
    url: str = ""
    element_ref: str = ""
    price: str = ""
    rating: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)


class PageObservation(BaseModel):
    """Sanitized snapshot of the current browser page state."""

    url: str = "about:blank"
    title: str = ""
    visible_text: str = ""
    elements: list[PageElementInfo] = Field(default_factory=list)
    search_results: list[SearchResultItem] = Field(default_factory=list)
    cart_summary: dict[str, Any] = Field(default_factory=dict)
    form_fields: dict[str, Any] = Field(default_factory=dict)
    document_info: dict[str, Any] = Field(default_factory=dict)
    downloads: list[dict[str, Any]] = Field(default_factory=list)
    modals: list[str] = Field(default_factory=list)
    has_captcha_or_auth_gate: bool = False
    captcha_or_auth_reason: str = ""
    screenshot_b64: str | None = None
    observation_id: str = Field(default_factory=lambda: f"obs_{uuid.uuid4().hex[:12]}")
    tab_id: str | None = None
    observed_at: str = Field(default_factory=_utc_now_iso)


class BrowserTaskState(BaseModel):
    """Persistent general-purpose goal-driven browser task state bound to a user + session."""

    task_id: str = Field(default_factory=lambda: f"btask_{uuid.uuid4().hex[:10]}")
    session_id: str = "default"
    owner_id: str = "local"
    task_category: str = "general"
    original_goal: str = ""
    latest_instruction: str = ""
    domain_context: dict[str, Any] = Field(default_factory=dict)
    requested_entities: list[str] = Field(default_factory=list)
    baseline_state: dict[str, Any] = Field(default_factory=dict)
    baseline_captured: bool = False
    extracted_evidence: list[dict[str, Any]] = Field(default_factory=list)
    form_context: dict[str, Any] = Field(default_factory=dict)
    requested_items: list[str] = Field(default_factory=list)
    baseline_cart_items: list[str] = Field(default_factory=list)
    newly_added_items: list[str] = Field(default_factory=list)
    restaurant_context: str = ""
    cart_baseline_captured: bool = False
    plan_steps: list[str] = Field(default_factory=list)
    current_step_index: int = 0
    completed_steps: list[str] = Field(default_factory=list)
    pending_steps: list[str] = Field(default_factory=list)
    failed_steps: list[str] = Field(default_factory=list)
    execution_history: list[dict[str, Any]] = Field(default_factory=list)
    current_url: str = "about:blank"
    current_title: str = ""
    active_tab_id: str | None = None
    tabs: list[BrowserTabInfo] = Field(default_factory=list)
    last_search_query: str = ""
    search_results: list[SearchResultItem] = Field(default_factory=list)
    selected_options: dict[str, Any] = Field(default_factory=dict)
    cart_or_form_state: dict[str, Any] = Field(default_factory=dict)
    status: BrowserTaskStatus = BrowserTaskStatus.IDLE
    connection_state: BrowserConnectionState = BrowserConnectionState.CONNECTED
    connection_mode: BrowserConnectionMode = BrowserConnectionMode.MANAGED_PROFILE
    browser_authorized: bool = True
    control_active: bool = False
    controlled_tab_id: str | None = None
    controller_role: str = "user"  # "user" | "hey_luck"
    connection_message: str = "Using Hey Luck persistent Microsoft Edge browser."
    cdp_endpoint: str = ""
    errors: list[str] = Field(default_factory=list)
    recovery_attempts: int = 0
    recovery_metadata: dict[str, Any] = Field(default_factory=dict)
    needs_reconciliation: bool = False
    clarification_question: str | None = None
    paused_reason: str | None = None
    expires_at: str | None = None
    pending_confirmation: dict[str, Any] | None = None
    final_outcome: str | None = None
    last_screenshot_b64: str | None = None
    has_blocker: bool = False
    blocker_reason: str = ""
    created_at: str = Field(default_factory=_utc_now_iso)
    updated_at: str = Field(default_factory=_utc_now_iso)

    def touch(self) -> None:
        self.updated_at = _utc_now_iso()

    def to_public_dict(self, *, include_screenshot: bool = True) -> dict[str, Any]:
        """Serialize safe public state for UI/WebSocket (never exposes secrets/cookies)."""
        data = self.model_dump()
        if not include_screenshot:
            data["last_screenshot_b64"] = None
        return data
