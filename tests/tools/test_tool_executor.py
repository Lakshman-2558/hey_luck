"""Unit tests for backend.tools.tool_executor."""

import time
import unittest
from backend.tools.permission_manager import PermissionManager
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import (
    PermissionLevel,
    ToolParameter,
    ToolRequest,
    ToolResult,
    ToolSchema,
)
from backend.tools.tool_validator import ToolValidator


def simple_add_handler(a: int, b: int) -> int:
    return a + b


def slow_handler() -> str:
    time.sleep(2.0)
    return "done"


def failing_handler() -> None:
    raise ValueError("Internal tool error")


class TestToolExecutor(unittest.TestCase):
    def setUp(self):
        self.registry = ToolRegistry()
        self.permission_manager = PermissionManager()
        self.validator = ToolValidator()
        self.executor = ToolExecutor(
            registry=self.registry,
            permission_manager=self.permission_manager,
            validator=self.validator,
            default_timeout_seconds=0.5,
        )

        self.add_schema = ToolSchema(
            name="add_numbers",
            description="Add two integers",
            permission_level=PermissionLevel.READ_ONLY,
            parameters=[
                ToolParameter(name="a", type="integer", description="First number", required=True),
                ToolParameter(name="b", type="integer", description="Second number", required=True),
            ],
        )

        self.delete_schema = ToolSchema(
            name="delete_file",
            description="Delete a file",
            permission_level=PermissionLevel.CONFIRMATION_REQUIRED,
            parameters=[
                ToolParameter(name="path", type="string", description="Path to file", required=True),
            ],
        )

        self.slow_schema = ToolSchema(
            name="slow_op",
            description="Slow operation",
            permission_level=PermissionLevel.LOW_RISK,
        )

        self.failing_schema = ToolSchema(
            name="fail_op",
            description="Failing operation",
            permission_level=PermissionLevel.LOW_RISK,
        )

    def test_successful_tool_execution(self):
        self.registry.register(self.add_schema, simple_add_handler)
        req = ToolRequest(tool_name="add_numbers", arguments={"a": 5, "b": 10})
        res = self.executor.execute(req)

        self.assertTrue(res.success)
        self.assertEqual(res.result, 15)
        self.assertGreater(res.execution_time_ms, 0)

    def test_unknown_tool_rejection(self):
        req = ToolRequest(tool_name="unregistered_tool", arguments={})
        res = self.executor.execute(req)

        self.assertFalse(res.success)
        self.assertIn("not registered", res.error)

    def test_invalid_argument_validation(self):
        self.registry.register(self.add_schema, simple_add_handler)
        # Pass a string instead of integer
        req = ToolRequest(tool_name="add_numbers", arguments={"a": "five", "b": 10})
        res = self.executor.execute(req)

        self.assertFalse(res.success)
        self.assertIn("must be an integer", res.error)

    def test_confirmation_required_blocks_unconfirmed_request(self):
        self.registry.register(self.delete_schema, lambda path: "deleted")
        req = ToolRequest(tool_name="delete_file", arguments={"path": "notes.txt"})

        # Unconfirmed
        res_unconfirmed = self.executor.execute(req, confirmed=False)
        self.assertFalse(res_unconfirmed.success)
        self.assertTrue(res_unconfirmed.metadata.get("needs_confirmation"))

        # Confirmed
        res_confirmed = self.executor.execute(req, confirmed=True)
        self.assertTrue(res_confirmed.success)
        self.assertEqual(res_confirmed.result, "deleted")

    def test_handler_exception_captured(self):
        self.registry.register(self.failing_schema, failing_handler)
        req = ToolRequest(tool_name="fail_op", arguments={})
        res = self.executor.execute(req)

        self.assertFalse(res.success)
        self.assertIn("Internal tool error", res.error)

    def test_handler_timeout_captured(self):
        self.registry.register(self.slow_schema, slow_handler)
        req = ToolRequest(tool_name="slow_op", arguments={})
        res = self.executor.execute(req)

        self.assertFalse(res.success)
        self.assertIn("timed out", res.error)


if __name__ == "__main__":
    unittest.main()
