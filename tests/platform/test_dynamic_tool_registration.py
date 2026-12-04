"""Unit tests for dynamic platform-aware tool registration."""

import pytest

from backend.platform.manager import (
    PlatformManager,
    get_platform_manager,
    reset_platform_manager,
)
from backend.platform.types import PlatformType
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tools import register_default_tools


@pytest.fixture(autouse=True)
def clean_platform():
    reset_platform_manager()
    yield
    reset_platform_manager()


class TestDynamicToolRegistration:
    def test_desktop_tool_registration(self):
        pm = get_platform_manager()
        pm.set_platform_type(PlatformType.DESKTOP)

        registry = ToolRegistry()
        register_default_tools(registry)

        tool_names = set(registry.list_tools())

        # Core tools must be present
        assert "calculate" in tool_names
        assert "get_time" in tool_names
        assert "rag_search_documents" in tool_names
        assert "create_reminder" in tool_names
        assert "send_email" in tool_names

        # Desktop tools must be present
        assert "type_text" in tool_names
        assert "mouse_click" in tool_names
        assert "focus_window" in tool_names
        assert "open_application" in tool_names
        assert "create_word_document" in tool_names

        # Mobile tools must NOT be present
        assert "get_current_location" not in tool_names
        assert "search_contacts" not in tool_names

    def test_mobile_tool_registration(self):
        pm = get_platform_manager()
        pm.set_platform_type(PlatformType.MOBILE)

        registry = ToolRegistry()
        register_default_tools(registry)

        tool_names = set(registry.list_tools())

        # Core tools must STILL be present
        assert "calculate" in tool_names
        assert "get_time" in tool_names
        assert "rag_search_documents" in tool_names
        assert "create_reminder" in tool_names
        assert "send_email" in tool_names

        # Desktop tools must NOT be present
        assert "type_text" not in tool_names
        assert "mouse_click" not in tool_names
        assert "focus_window" not in tool_names
        assert "open_application" not in tool_names
        assert "create_word_document" not in tool_names

        # Mobile tools MUST be present
        assert "get_current_location" in tool_names
        assert "search_contacts" in tool_names
        assert "send_mobile_notification" in tool_names
