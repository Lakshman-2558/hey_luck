"""Unit tests for backend.tools.tool_schema."""

import unittest
from backend.tools.tool_schema import (
    PermissionLevel,
    ToolParameter,
    ToolRequest,
    ToolResult,
    ToolSchema,
)


class TestToolSchema(unittest.TestCase):
    def test_permission_level_values(self):
        self.assertEqual(PermissionLevel.READ_ONLY.value, "READ_ONLY")
        self.assertEqual(PermissionLevel.LOW_RISK.value, "LOW_RISK")
        self.assertEqual(PermissionLevel.CONFIRMATION_REQUIRED.value, "CONFIRMATION_REQUIRED")
        self.assertEqual(PermissionLevel.HIGH_RISK.value, "HIGH_RISK")

    def test_tool_parameter_creation(self):
        param = ToolParameter(
            name="application",
            type="string",
            description="Application name",
            required=True,
            allowed_values=["chrome", "vscode"],
        )
        self.assertEqual(param.name, "application")
        self.assertEqual(param.type, "string")
        self.assertTrue(param.required)
        self.assertEqual(param.allowed_values, ["chrome", "vscode"])

    def test_tool_schema_gemini_declaration(self):
        schema = ToolSchema(
            name="open_application",
            description="Open an approved application",
            permission_level=PermissionLevel.LOW_RISK,
            parameters=[
                ToolParameter(
                    name="application",
                    type="string",
                    description="Name of application to open",
                    required=True,
                    allowed_values=["chrome", "vscode", "notepad"],
                )
            ],
        )

        decl = schema.to_gemini_declaration()
        self.assertEqual(decl["name"], "open_application")
        self.assertEqual(decl["description"], "Open an approved application")
        self.assertIn("parameters", decl)
        params_decl = decl["parameters"]
        self.assertEqual(params_decl["type"], "OBJECT")
        self.assertIn("application", params_decl["properties"])
        self.assertEqual(params_decl["required"], ["application"])
        self.assertEqual(params_decl["properties"]["application"]["enum"], ["chrome", "vscode", "notepad"])

    def test_tool_request_and_result(self):
        req = ToolRequest(tool_name="get_time", arguments={"timezone": "UTC"})
        self.assertEqual(req.tool_name, "get_time")
        self.assertEqual(req.arguments["timezone"], "UTC")

        res_success = ToolResult(
            success=True,
            tool_name="get_time",
            result="10:25 AM",
            execution_time_ms=1.5,
        )
        self.assertTrue(res_success.success)
        self.assertEqual(res_success.result, "10:25 AM")

        res_fail = ToolResult(
            success=False,
            tool_name="open_application",
            error="Application not allowed",
        )
        self.assertFalse(res_fail.success)
        self.assertEqual(res_fail.error, "Application not allowed")


if __name__ == "__main__":
    unittest.main()
