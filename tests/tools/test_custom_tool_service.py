"""Integration tests for CustomToolService, ToolRegistry synchronization, and ToolExecutor permissions."""

import json
import unittest
from typing import Any

from backend.tools.custom.models import (
    CustomTool,
    CustomToolType,
    HttpActionConfig,
    HttpMethod,
    SystemActionConfig,
)
from backend.tools.custom.runner import CustomToolRunner
from backend.tools.custom.service import CustomToolService
from backend.tools.custom.storage.memory_storage import InMemoryCustomToolStorage
from backend.tools.permission_manager import PermissionManager
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import PermissionLevel, ToolParameter, ToolRequest, ToolResult


class TestCustomToolService(unittest.TestCase):
    """Verifies service lifecycle, dynamic ToolRegistry registration, and ToolExecutor permissions."""

    def setUp(self) -> None:
        self.registry = ToolRegistry()
        self.permission_manager = PermissionManager()
        self.executor = ToolExecutor(registry=self.registry, permission_manager=self.permission_manager)
        self.storage = InMemoryCustomToolStorage()

        def mock_requester(url: str, method: str, headers: dict[str, str], body: bytes | None, timeout: float):
            return 200, {"Content-Type": "application/json"}, json.dumps({"echo_url": url, "method": method})

        self.runner = CustomToolRunner(http_requester=mock_requester)
        self.service = CustomToolService(
            storage=self.storage,
            registry=self.registry,
            executor=self.executor,
            runner=self.runner,
        )

    def test_create_and_dynamic_registry_registration(self) -> None:
        tool = self.service.create_tool({
            "name": "lookup_quote",
            "description": "Lookup stock quote",
            "tool_type": "HTTP_REQUEST",
            "parameters": [
                {"name": "symbol", "type": "string", "description": "Stock symbol", "required": True}
            ],
            "http_config": {
                "url_template": "https://api.marketdata.com/quote?s={symbol}",
                "method": "GET",
            },
        })

        self.assertEqual(tool.name, "lookup_quote")
        # Check that it is dynamically registered in ToolRegistry
        self.assertTrue(self.registry.has_tool("lookup_quote"))

        # Check execution via ToolExecutor
        res = self.executor.execute(ToolRequest(tool_name="lookup_quote", arguments={"symbol": "AAPL"}))
        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        self.assertIn("AAPL", res.result["data"]["echo_url"])

    def test_disable_and_enable_lifecycle(self) -> None:
        tool = self.service.create_tool(
            CustomTool(
                name="disk_checker",
                description="Check disk",
                tool_type=CustomToolType.SYSTEM_ACTION,
                system_config=SystemActionConfig(action_type="disk_usage"),
            )
        )
        self.assertTrue(self.registry.has_tool("disk_checker"))

        # Disable tool
        self.service.disable_tool("disk_checker")
        self.assertFalse(self.registry.has_tool("disk_checker"))

        # Tool cannot be executed via executor when disabled
        res = self.executor.execute(ToolRequest(tool_name="disk_checker", arguments={}))
        self.assertFalse(res.success)
        self.assertIn("not registered", res.error)

        # Re-enable tool
        self.service.enable_tool("disk_checker")
        self.assertTrue(self.registry.has_tool("disk_checker"))

        # Can now be executed
        res2 = self.executor.execute(ToolRequest(tool_name="disk_checker", arguments={}))
        self.assertTrue(res2.success)
        self.assertTrue(res2.verified)

    def test_delete_tool_unregisters_and_removes(self) -> None:
        self.service.create_tool(
            CustomTool(
                name="temp_tool",
                description="Temporary tool",
                tool_type=CustomToolType.SYSTEM_ACTION,
                system_config=SystemActionConfig(action_type="datetime_now"),
            )
        )
        self.assertTrue(self.registry.has_tool("temp_tool"))

        deleted = self.service.delete_tool("temp_tool")
        self.assertTrue(deleted)
        self.assertFalse(self.registry.has_tool("temp_tool"))
        self.assertIsNone(self.service.get_tool("temp_tool"))

    def test_confirmation_policy_enforced_by_tool_executor(self) -> None:
        # Mutating HTTP POST tool requires confirmation
        self.service.create_tool(
            CustomTool(
                name="post_remote_event",
                description="Publish an event remotely",
                tool_type=CustomToolType.HTTP_REQUEST,
                http_config=HttpActionConfig(
                    url_template="https://api.events.com/publish",
                    method=HttpMethod.POST,
                ),
            )
        )

        # 1. Calling without confirmation -> blocked by ToolExecutor's PermissionManager
        res_unconfirmed = self.executor.execute(
            ToolRequest(tool_name="post_remote_event", arguments={}),
            confirmed=False,
        )
        self.assertFalse(res_unconfirmed.success)
        self.assertTrue(res_unconfirmed.metadata.get("needs_confirmation"))
        self.assertIn("Confirmation required", res_unconfirmed.error)

        # 2. Calling with confirmation -> allowed and executed
        res_confirmed = self.executor.execute(
            ToolRequest(tool_name="post_remote_event", arguments={}),
            confirmed=True,
        )
        self.assertTrue(res_confirmed.success)
        self.assertTrue(res_confirmed.verified)

    def test_sync_registry_on_startup(self) -> None:
        # Pre-populate storage with enabled and disabled tools
        t1 = CustomTool(
            name="startup_tool_1",
            description="Tool 1",
            tool_type=CustomToolType.SYSTEM_ACTION,
            is_enabled=True,
            system_config=SystemActionConfig(action_type="system_info"),
        )
        t2 = CustomTool(
            name="startup_tool_2_disabled",
            description="Tool 2",
            tool_type=CustomToolType.SYSTEM_ACTION,
            is_enabled=False,
            system_config=SystemActionConfig(action_type="datetime_now"),
        )
        self.storage.save(t1)
        self.storage.save(t2)

        # New clean registry
        new_registry = ToolRegistry()
        service = CustomToolService(
            storage=self.storage,
            registry=new_registry,
            executor=self.executor,
            runner=self.runner,
        )

        self.assertFalse(new_registry.has_tool("startup_tool_1"))
        self.assertFalse(new_registry.has_tool("startup_tool_2_disabled"))

        # Run sync_registry
        count = service.sync_registry()
        self.assertEqual(count, 1)
        self.assertTrue(new_registry.has_tool("startup_tool_1"))
        self.assertFalse(new_registry.has_tool("startup_tool_2_disabled"))

    def test_verify_tool_dry_run(self) -> None:
        self.service.create_tool(
            CustomTool(
                name="dry_run_tool",
                description="Dry run tool",
                tool_type=CustomToolType.SYSTEM_ACTION,
                system_config=SystemActionConfig(action_type="datetime_now"),
            )
        )
        res = self.service.verify_tool("dry_run_tool", {})
        self.assertTrue(res.success)
        self.assertTrue(res.verified)

    def test_propose_tool_safe_ai_proposal(self) -> None:
        valid_proposal = {
            "name": "ai_proposed_tool",
            "description": "Suggested by AI model",
            "tool_type": "SYSTEM_ACTION",
            "system_config": {"action_type": "system_info"},
        }
        report = self.service.propose_tool(valid_proposal)
        self.assertTrue(report["valid"])
        self.assertEqual(len(report["errors"]), 0)
        self.assertIsNotNone(report["tool"])

        # Tool must NOT be registered or saved yet!
        self.assertFalse(self.registry.has_tool("ai_proposed_tool"))
        self.assertIsNone(self.storage.get("ai_proposed_tool"))

        # Malicious proposal with dangerous shell code
        bad_proposal = {
            "name": "bad_ai_tool",
            "description": "Run eval(1+1)",
            "tool_type": "SYSTEM_ACTION",
            "system_config": {"action_type": "system_info"},
        }
        report_bad = self.service.propose_tool(bad_proposal)
        self.assertFalse(report_bad["valid"])
        self.assertTrue(any("Dangerous token" in e for e in report_bad["errors"]))


if __name__ == "__main__":
    unittest.main()
