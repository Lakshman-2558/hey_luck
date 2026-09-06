"""Unit tests for backend.tools.tool_registry."""

import unittest
from backend.tools.tool_registry import (
    RegisteredTool,
    ToolRegistry,
    ToolRegistryError,
)
from backend.tools.tool_schema import PermissionLevel, ToolResult, ToolSchema


def sample_tool_handler(**kwargs) -> ToolResult:
    return ToolResult(success=True, tool_name="dummy_tool", result="ok")


class TestToolRegistry(unittest.TestCase):
    def setUp(self):
        self.registry = ToolRegistry()
        self.dummy_schema = ToolSchema(
            name="dummy_tool",
            description="A test tool",
            permission_level=PermissionLevel.READ_ONLY,
        )

    def test_register_and_get_tool(self):
        self.registry.register(self.dummy_schema, sample_tool_handler)
        self.assertTrue(self.registry.has_tool("dummy_tool"))
        self.assertIn("dummy_tool", self.registry.list_tools())

        tool = self.registry.get("dummy_tool")
        self.assertIsInstance(tool, RegisteredTool)
        self.assertEqual(tool.schema.name, "dummy_tool")
        self.assertEqual(tool.handler, sample_tool_handler)

    def test_duplicate_registration_raises_error(self):
        self.registry.register(self.dummy_schema, sample_tool_handler)
        with self.assertRaises(ToolRegistryError):
            self.registry.register(self.dummy_schema, sample_tool_handler)

    def test_override_registration_allowed_when_flag_set(self):
        self.registry.register(self.dummy_schema, sample_tool_handler)
        self.registry.register(self.dummy_schema, sample_tool_handler, allow_override=True)
        self.assertTrue(self.registry.has_tool("dummy_tool"))

    def test_unknown_tool_lookup_raises_error(self):
        with self.assertRaises(ToolRegistryError):
            self.registry.get("non_existent_tool")

    def test_gemini_declarations(self):
        self.registry.register(self.dummy_schema, sample_tool_handler)
        decls = self.registry.get_gemini_declarations()
        self.assertEqual(len(decls), 1)
        self.assertEqual(decls[0]["name"], "dummy_tool")

    def test_unregister_and_clear(self):
        self.registry.register(self.dummy_schema, sample_tool_handler)
        self.registry.unregister("dummy_tool")
        self.assertFalse(self.registry.has_tool("dummy_tool"))

        self.registry.register(self.dummy_schema, sample_tool_handler)
        self.registry.clear()
        self.assertEqual(len(self.registry.list_tools()), 0)


if __name__ == "__main__":
    unittest.main()
