"""Unit tests for CustomToolRunner covering HTTP actions, system actions, and workflows."""

import json
import unittest
from typing import Any
from unittest.mock import MagicMock

from backend.tools.custom.models import (
    CustomTool,
    CustomToolType,
    HttpActionConfig,
    HttpMethod,
    SystemActionConfig,
    WorkflowConfig,
    WorkflowStep,
)
from backend.tools.custom.runner import CustomToolRunner
from backend.tools.custom.validator import CustomToolValidator
from backend.tools.tool_schema import PermissionLevel, ToolParameter, ToolRequest, ToolResult


class TestCustomToolRunner(unittest.TestCase):
    """Verifies execution, parameter substitution, SSRF runtime validation, and workflow chaining."""

    def test_http_runner_successful_execution(self) -> None:
        captured_requests: list[dict[str, Any]] = []

        def mock_requester(url: str, method: str, headers: dict[str, str], body: bytes | None, timeout: float):
            captured_requests.append({
                "url": url,
                "method": method,
                "headers": headers,
                "body": body,
                "timeout": timeout,
            })
            return 200, {"Content-Type": "application/json", "Authorization": "Bearer secret_123"}, json.dumps({"temp": 24, "unit": "C"})

        runner = CustomToolRunner(http_requester=mock_requester)

        tool = CustomTool(
            name="get_city_weather",
            description="Fetch weather",
            tool_type=CustomToolType.HTTP_REQUEST,
            parameters=[ToolParameter(name="city", type="string", description="City", required=True)],
            http_config=HttpActionConfig(
                url_template="https://api.weather.com/v1/forecast?q={city}",
                method=HttpMethod.GET,
                headers={"Authorization": "Bearer token_xyz", "X-App": "HeyLuck"},
            ),
        )

        res = runner.execute(tool, {"city": "San Francisco"})
        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        self.assertEqual(res.result["status_code"], 200)
        self.assertEqual(res.result["data"]["temp"], 24)

        # Check URL encoded city in captured request
        self.assertEqual(captured_requests[0]["url"], "https://api.weather.com/v1/forecast?q=San%20Francisco")

        # Verify sensitive header was redacted in result metadata
        self.assertEqual(res.result["headers"]["Authorization"], "[REDACTED]")
        self.assertEqual(res.result["headers"]["Content-Type"], "application/json")

    def test_http_runner_fails_on_unallowed_status_code(self) -> None:
        def mock_error_requester(url: str, method: str, headers: dict[str, str], body: bytes | None, timeout: float):
            return 500, {}, json.dumps({"error": "Internal Server Error"})

        runner = CustomToolRunner(http_requester=mock_error_requester)

        tool = CustomTool(
            name="flaky_service",
            description="Service with errors",
            tool_type=CustomToolType.HTTP_REQUEST,
            http_config=HttpActionConfig(
                url_template="https://api.example.com/data",
                allowed_status_codes=[200, 201],
            ),
        )

        res = runner.execute(tool, {})
        self.assertFalse(res.success)
        self.assertFalse(res.verified)
        self.assertIn("500 not in allowed status codes", res.error)

    def test_http_runner_blocks_ssrf_at_runtime_before_request(self) -> None:
        called = False

        def mock_requester(*args: Any, **kwargs: Any):
            nonlocal called
            called = True
            return 200, {}, "{}"

        runner = CustomToolRunner(validator=CustomToolValidator(allow_private_ips=False), http_requester=mock_requester)

        tool = CustomTool(
            name="dynamic_host_tool",
            description="Dynamic target host",
            tool_type=CustomToolType.HTTP_REQUEST,
            parameters=[ToolParameter(name="target_ip", type="string", description="Target", required=True)],
            http_config=HttpActionConfig(url_template="http://{target_ip}/admin"),
        )

        # Passing loopback/internal IP at runtime
        res = runner.execute(tool, {"target_ip": "127.0.0.1"})
        self.assertFalse(res.success)
        self.assertFalse(res.verified)
        self.assertIn("Security violation", res.error)
        self.assertFalse(called, "Network request must never be sent for unsafe resolved URL!")

    def test_system_action_runner(self) -> None:
        runner = CustomToolRunner()

        # system_info
        tool_sys = CustomTool(
            name="sys_diag",
            description="System info",
            tool_type=CustomToolType.SYSTEM_ACTION,
            system_config=SystemActionConfig(action_type="system_info"),
        )
        res = runner.execute(tool_sys, {})
        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        self.assertIn("platform", res.result)
        self.assertIn("python_version", res.result)

        # disk_usage
        tool_disk = CustomTool(
            name="check_disk",
            description="Disk usage",
            tool_type=CustomToolType.SYSTEM_ACTION,
            system_config=SystemActionConfig(action_type="disk_usage"),
        )
        res_disk = runner.execute(tool_disk, {"path": "."})
        self.assertTrue(res_disk.success)
        self.assertTrue(res_disk.verified)
        self.assertIn("free_bytes", res_disk.result)

        # datetime_now
        tool_date = CustomTool(
            name="now_time",
            description="Current time",
            tool_type=CustomToolType.SYSTEM_ACTION,
            system_config=SystemActionConfig(action_type="datetime_now"),
        )
        res_date = runner.execute(tool_date, {})
        self.assertTrue(res_date.success)
        self.assertTrue(res_date.verified)
        self.assertIn("iso", res_date.result)

    def test_workflow_runner_chaining_via_tool_executor(self) -> None:
        mock_executor = MagicMock()

        # Mock step 1: fetches data
        def mock_step_execute(request: ToolRequest):
            if request.tool_name == "step1_tool":
                return ToolResult(
                    success=True,
                    tool_name="step1_tool",
                    result={"city": request.arguments["city"], "temp": 75},
                    verified=True,
                )
            elif request.tool_name == "step2_tool":
                temp = request.arguments["temperature"]
                return ToolResult(
                    success=True,
                    tool_name="step2_tool",
                    result=f"The temperature is {temp} degrees.",
                    verified=True,
                )
            return ToolResult(success=False, tool_name=request.tool_name, error="Unknown tool")

        mock_executor.execute.side_effect = mock_step_execute

        runner = CustomToolRunner()

        workflow_tool = CustomTool(
            name="weather_reporter",
            description="Report weather in text",
            tool_type=CustomToolType.WORKFLOW,
            parameters=[ToolParameter(name="city", type="string", description="City", required=True)],
            workflow_config=WorkflowConfig(
                steps=[
                    WorkflowStep(step_id="step_a", tool_name="step1_tool", arguments={"city": "{city}"}),
                    WorkflowStep(
                        step_id="step_b",
                        tool_name="step2_tool",
                        arguments={"temperature": "{step_a.result.temp}"},
                    ),
                ],
                output_mapping="{step_b.result}",
            ),
        )

        res = runner.execute(workflow_tool, {"city": "Miami"}, tool_executor=mock_executor)
        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        self.assertEqual(res.result, "The temperature is 75 degrees.")
        self.assertEqual(mock_executor.execute.call_count, 2)

    def test_workflow_runner_stop_on_failure(self) -> None:
        mock_executor = MagicMock()
        mock_executor.execute.return_value = ToolResult(
            success=False,
            tool_name="failing_tool",
            error="API key expired",
            verified=False,
        )

        runner = CustomToolRunner()

        workflow_tool = CustomTool(
            name="fail_workflow",
            description="Failing flow",
            tool_type=CustomToolType.WORKFLOW,
            workflow_config=WorkflowConfig(
                steps=[
                    WorkflowStep(step_id="step_1", tool_name="failing_tool", arguments={}, stop_on_failure=True),
                    WorkflowStep(step_id="step_2", tool_name="unreached_tool", arguments={}),
                ]
            ),
        )

        res = runner.execute(workflow_tool, {}, tool_executor=mock_executor)
        self.assertFalse(res.success)
        self.assertFalse(res.verified)
        self.assertIn("failed: API key expired", res.error)
        self.assertEqual(mock_executor.execute.call_count, 1)


if __name__ == "__main__":
    unittest.main()
