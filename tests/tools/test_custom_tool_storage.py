"""Unit tests for CustomTool persistence in SQLite and In-Memory storage engines."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path

from backend.tools.custom.models import (
    CustomTool,
    CustomToolType,
    HttpActionConfig,
    HttpMethod,
    SystemActionConfig,
    WorkflowConfig,
    WorkflowStep,
)
from backend.tools.custom.storage.memory_storage import InMemoryCustomToolStorage
from backend.tools.custom.storage.sqlite_storage import SQLiteCustomToolStorage
from backend.tools.tool_schema import PermissionLevel, ToolParameter


class TestCustomToolStorage(unittest.TestCase):
    """Verifies CRUD, enable/disable toggling, and query behavior."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = Path(self.temp_dir) / "test_custom_tools.db"
        self.sqlite_storage = SQLiteCustomToolStorage(db_path=self.db_path)
        self.mem_storage = InMemoryCustomToolStorage()

    def tearDown(self) -> None:
        try:
            shutil.rmtree(self.temp_dir, ignore_errors=True)
        except Exception:
            pass

    def _make_sample_tool(self, name: str = "test_tool", is_enabled: bool = True) -> CustomTool:
        return CustomTool(
            name=name,
            description="A test tool for storage",
            tool_type=CustomToolType.HTTP_REQUEST,
            parameters=[ToolParameter(name="q", type="string", description="Query", required=True)],
            http_config=HttpActionConfig(
                url_template="https://api.example.com/search?q={q}",
                method=HttpMethod.GET,
            ),
            is_enabled=is_enabled,
            permission_level=PermissionLevel.LOW_RISK,
        )

    def test_in_memory_storage_crud(self) -> None:
        tool = self._make_sample_tool("mem_tool")

        # Save and get
        self.mem_storage.save(tool)
        fetched = self.mem_storage.get(tool.id)
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched.name, "mem_tool")

        # Get by name
        fetched_by_name = self.mem_storage.get("mem_tool")
        self.assertIsNotNone(fetched_by_name)
        self.assertEqual(fetched_by_name.id, tool.id)

        # List tools
        tools = self.mem_storage.list_tools()
        self.assertEqual(len(tools), 1)

        # Disable
        self.mem_storage.disable("mem_tool")
        disabled_tool = self.mem_storage.get("mem_tool")
        self.assertFalse(disabled_tool.is_enabled)

        # List only enabled
        self.assertEqual(len(self.mem_storage.list_tools(include_disabled=False)), 0)

        # Enable
        self.mem_storage.enable("mem_tool")
        enabled_tool = self.mem_storage.get("mem_tool")
        self.assertTrue(enabled_tool.is_enabled)

        # Delete
        deleted = self.mem_storage.delete("mem_tool")
        self.assertTrue(deleted)
        self.assertIsNone(self.mem_storage.get("mem_tool"))

    def test_sqlite_storage_crud_and_persistence(self) -> None:
        tool = self._make_sample_tool("sqlite_tool")

        # Save
        self.sqlite_storage.save(tool)

        # Fetch by ID
        fetched = self.sqlite_storage.get(tool.id)
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched.name, "sqlite_tool")
        self.assertEqual(fetched.tool_type, CustomToolType.HTTP_REQUEST)
        self.assertIsNotNone(fetched.http_config)
        self.assertEqual(fetched.http_config.method, HttpMethod.GET)

        # Fetch by Name
        fetched_name = self.sqlite_storage.get("sqlite_tool")
        self.assertIsNotNone(fetched_name)
        self.assertEqual(fetched_name.id, tool.id)

        # Update
        fetched.description = "Updated description"
        self.sqlite_storage.save(fetched)
        updated = self.sqlite_storage.get(tool.id)
        self.assertEqual(updated.description, "Updated description")

        # Disable
        self.sqlite_storage.disable(tool.id)
        tool_disabled = self.sqlite_storage.get(tool.id)
        self.assertFalse(tool_disabled.is_enabled)

        # Filter enabled
        self.assertEqual(len(self.sqlite_storage.list_tools(include_disabled=False)), 0)
        self.assertEqual(len(self.sqlite_storage.list_tools(include_disabled=True)), 1)

        # Re-enable
        self.sqlite_storage.enable(tool.id)
        tool_enabled = self.sqlite_storage.get(tool.id)
        self.assertTrue(tool_enabled.is_enabled)

        # Test persistence across new storage instance on same DB file
        new_storage_instance = SQLiteCustomToolStorage(db_path=self.db_path)
        persisted = new_storage_instance.get("sqlite_tool")
        self.assertIsNotNone(persisted)
        self.assertEqual(persisted.name, "sqlite_tool")
        self.assertTrue(persisted.is_enabled)

        # Delete
        self.sqlite_storage.delete("sqlite_tool")
        self.assertIsNone(self.sqlite_storage.get("sqlite_tool"))


if __name__ == "__main__":
    unittest.main()
