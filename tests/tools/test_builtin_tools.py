"""Unit tests for built-in System, Browser, and File tools."""

import tempfile
import unittest
from pathlib import Path

from backend.tools.permission_manager import PermissionManager
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import ToolRequest
from backend.tools.tool_validator import ToolValidator
from backend.tools.tools import register_default_tools
from backend.tools.tools.browser_tools import open_website_handler, search_web_handler
from backend.tools.tools.file_tools import (
    create_file_handler,
    delete_file_handler,
    list_files_handler,
    read_file_handler,
)
from backend.tools.tools.system_tools import (
    calculate_handler,
    get_date_handler,
    get_system_info_handler,
    get_time_handler,
    open_application_handler,
)


class TestBuiltinTools(unittest.TestCase):
    def setUp(self):
        self.registry = ToolRegistry()
        register_default_tools(self.registry)
        self.temp_workspace = tempfile.TemporaryDirectory()
        self.workspace_path = Path(self.temp_workspace.name)

        self.validator = ToolValidator(workspace_dir=self.workspace_path)
        self.executor = ToolExecutor(
            registry=self.registry,
            permission_manager=PermissionManager(),
            validator=self.validator,
        )

    def tearDown(self):
        self.temp_workspace.cleanup()

    def test_get_time_and_date(self):
        res_time = get_time_handler()
        self.assertTrue(res_time.success)
        self.assertIn("Current time", res_time.result)

        res_date = get_date_handler()
        self.assertTrue(res_date.success)
        self.assertIn("Today is", res_date.result)

    def test_calculate_safe_math(self):
        res = calculate_handler("15 * 4 + 10")
        self.assertTrue(res.success)
        self.assertEqual(res.result, "15 * 4 + 10 = 70")

        res_invalid = calculate_handler("__import__('os').system('dir')")
        self.assertFalse(res_invalid.success)
        self.assertIn("unsupported operators", res_invalid.error)

    def test_get_system_info(self):
        res = get_system_info_handler()
        self.assertTrue(res.success)
        self.assertIn("OS:", res.result)

    def test_open_application_allowlist(self):
        # Disallowed application
        res_fail = open_application_handler("photoshop")
        self.assertFalse(res_fail.success)
        self.assertIn("not in the allowed application list", res_fail.error)

        # Allowed application key exists
        self.assertTrue(self.registry.has_tool("open_application"))

    def test_open_website_security(self):
        res_fail = open_website_handler("file:///etc/passwd")
        self.assertFalse(res_fail.success)
        self.assertIn("Blocked invalid or unsafe URL protocol", res_fail.error)

    def test_file_tools_in_workspace(self):
        # 1. Create file inside workspace
        req_create = ToolRequest(
            tool_name="create_file",
            arguments={"path": "notes.txt", "content": "Hello Hey Luck"},
        )
        res_create = self.executor.execute(req_create)
        self.assertTrue(res_create.success)

        # 2. Read file
        req_read = ToolRequest(tool_name="read_file", arguments={"path": "notes.txt"})
        res_read = self.executor.execute(req_read)
        self.assertTrue(res_read.success)
        self.assertEqual(res_read.result, "Hello Hey Luck")

        # 3. List files
        req_list = ToolRequest(tool_name="list_files", arguments={"directory": "."})
        res_list = self.executor.execute(req_list)
        self.assertTrue(res_list.success)
        file_names = [item["name"] for item in res_list.result]
        self.assertIn("notes.txt", file_names)

        # 4. Delete file (requires confirmation)
        req_del = ToolRequest(tool_name="delete_file", arguments={"path": "notes.txt"})
        res_unconfirmed = self.executor.execute(req_del, confirmed=False)
        self.assertFalse(res_unconfirmed.success)

        res_confirmed = self.executor.execute(req_del, confirmed=True)
        self.assertTrue(res_confirmed.success)

    def test_path_traversal_prevention(self):
        req = ToolRequest(
            tool_name="read_file", arguments={"path": "../../Windows/System32/config/SAM"}
        )
        res = self.executor.execute(req)
        self.assertFalse(res.success)
        self.assertIn("outside the safe workspace boundary", res.error)


if __name__ == "__main__":
    unittest.main()
