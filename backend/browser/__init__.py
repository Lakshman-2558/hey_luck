"""Persistent Browser Agent package (models, security, Playwright Edge driver, session manager)."""

from backend.browser.models import (
    BrowserTabInfo,
    BrowserTaskState,
    BrowserTaskStatus,
    PageElementInfo,
    PageObservation,
    SearchResultItem,
)
from backend.browser.session_manager import (
    BrowserSessionManager,
    get_browser_session_manager,
    reset_browser_session_manager,
)

__all__ = [
    "BrowserSessionManager",
    "BrowserTabInfo",
    "BrowserTaskState",
    "BrowserTaskStatus",
    "PageElementInfo",
    "PageObservation",
    "SearchResultItem",
    "get_browser_session_manager",
    "reset_browser_session_manager",
]
