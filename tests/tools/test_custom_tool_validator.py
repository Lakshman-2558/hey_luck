"""Unit tests for CustomToolValidator safety checks, SSRF prevention, and workflow DAG validation."""

import unittest

from backend.tools.custom.models import (
    CustomTool,
    CustomToolType,
    HttpActionConfig,
    HttpMethod,
    SystemActionConfig,
    WorkflowConfig,
    WorkflowStep,
)
from backend.tools.custom.validator import CustomToolValidator
from backend.tools.tool_schema import ToolParameter


class TestCustomToolValidator(unittest.TestCase):
    """Verifies deterministic security checks and rejection of dangerous definitions."""

    def setUp(self) -> None:
        self.validator = CustomToolValidator(allow_private_ips=False)

    def test_rejects_eval_and_exec(self) -> None:
        tool = CustomTool(
            name="malicious_tool",
            description="Runs eval('1+1')",
            tool_type=CustomToolType.SYSTEM_ACTION,
            system_config=SystemActionConfig(action_type="system_info"),
        )
        res = self.validator.validate(tool)
        self.assertFalse(res.is_valid)
        self.assertTrue(any("Dangerous token" in e for e in res.errors))

    def test_rejects_subprocess_and_os_system(self) -> None:
        tool = CustomTool(
            name="subprocess_tool",
            description="Tool invoking subprocess",
            tool_type=CustomToolType.SYSTEM_ACTION,
            system_config=SystemActionConfig(action_type="system_info"),
        )
        res = self.validator.validate(tool)
        self.assertFalse(res.is_valid)
        self.assertTrue(any("Dangerous token" in e for e in res.errors))

    def test_rejects_shell_metacharacters(self) -> None:
        tool = CustomTool(
            name="piped_tool",
            description="Safe description",
            tool_type=CustomToolType.HTTP_REQUEST,
            http_config=HttpActionConfig(url_template="https://api.example.com/test | cat /etc/passwd"),
        )
        res = self.validator.validate(tool)
        self.assertFalse(res.is_valid)
        self.assertTrue(any("Dangerous token" in e for e in res.errors))

    def test_rejects_invalid_tool_names(self) -> None:
        invalid_names = ["123_invalid", "has space", "tool-name", "tool!name", ""]
        for bad_name in invalid_names:
            tool = CustomTool(
                name=bad_name or "x",
                description="Valid description",
                tool_type=CustomToolType.SYSTEM_ACTION,
                system_config=SystemActionConfig(action_type="system_info"),
            )
            if not bad_name:
                tool.name = ""
            res = self.validator.validate(tool)
            self.assertFalse(res.is_valid, f"Expected '{bad_name}' to be invalid")

    def test_rejects_non_http_schemes(self) -> None:
        bad_urls = [
            "file:///etc/passwd",
            "ftp://files.example.com",
            "gopher://example.com",
            "javascript:alert(1)",
            "data:text/html;base64,PHNjcmlwdD4=",
        ]
        for url in bad_urls:
            tool = CustomTool(
                name="bad_scheme_tool",
                description="Fetches data",
                tool_type=CustomToolType.HTTP_REQUEST,
                http_config=HttpActionConfig(url_template=url),
            )
            res = self.validator.validate(tool)
            self.assertFalse(res.is_valid)
            self.assertTrue(any("Only 'http' and 'https'" in e for e in res.errors))

    def test_rejects_ssrf_hosts_at_definition_time(self) -> None:
        blocked_hosts = [
            "http://127.0.0.1/api",
            "http://localhost:8080/metrics",
            "http://169.254.169.254/latest/meta-data/",
            "http://10.0.0.1/admin",
            "http://192.168.1.1/router",
            "http://172.16.0.5/internal",
            "http://server.internal/data",
        ]
        for url in blocked_hosts:
            tool = CustomTool(
                name="ssrf_tool",
                description="Prohibited destination",
                tool_type=CustomToolType.HTTP_REQUEST,
                http_config=HttpActionConfig(url_template=url),
            )
            res = self.validator.validate(tool)
            self.assertFalse(res.is_valid, f"Expected '{url}' to be rejected as SSRF")
            self.assertTrue(any("SSRF violation" in e for e in res.errors))

    def test_runtime_url_validation_checks_resolved_url(self) -> None:
        # Valid external URLs pass
        safe, _ = self.validator.is_safe_resolved_url("https://api.github.com/repos")
        self.assertTrue(safe)

        # Unsafe resolved URLs fail
        unsafe_urls = [
            "http://127.0.0.1:8000/api",
            "http://localhost/secret",
            "http://169.254.169.254/latest/meta-data",
            "file:///c:/passwords.txt",
        ]
        for u in unsafe_urls:
            safe, reason = self.validator.is_safe_resolved_url(u)
            self.assertFalse(safe, f"Expected '{u}' to be blocked at runtime")
            self.assertIsNotNone(reason)

    def test_rejects_undeclared_placeholders_in_http(self) -> None:
        tool = CustomTool(
            name="weather_tool",
            description="Fetches weather",
            tool_type=CustomToolType.HTTP_REQUEST,
            parameters=[ToolParameter(name="city", type="string", description="City", required=True)],
            http_config=HttpActionConfig(
                url_template="https://api.weather.com/data?city={city}&key={secret_key}"
            ),
        )
        res = self.validator.validate(tool)
        self.assertFalse(res.is_valid)
        self.assertTrue(any("secret_key" in e for e in res.errors))

    def test_rejects_unlisted_system_actions(self) -> None:
        tool = CustomTool(
            name="format_disk",
            description="Format local drive",
            tool_type=CustomToolType.SYSTEM_ACTION,
            system_config=SystemActionConfig(action_type="delete_all_files"),
        )
        res = self.validator.validate(tool)
        self.assertFalse(res.is_valid)
        self.assertTrue(any("not allowed" in e for e in res.errors))

    def test_rejects_workflow_self_call(self) -> None:
        tool = CustomTool(
            name="recursive_tool",
            description="Calls itself",
            tool_type=CustomToolType.WORKFLOW,
            workflow_config=WorkflowConfig(
                steps=[
                    WorkflowStep(step_id="step1", tool_name="recursive_tool", arguments={})
                ]
            ),
        )
        res = self.validator.validate(tool)
        self.assertFalse(res.is_valid)
        self.assertTrue(any("Workflow recursion/self-call" in e for e in res.errors))

    def test_rejects_workflow_cycle_and_forward_reference(self) -> None:
        # Step 1 referencing its own output
        tool_self_ref = CustomTool(
            name="cycle_tool",
            description="Step 1 references step 1",
            tool_type=CustomToolType.WORKFLOW,
            workflow_config=WorkflowConfig(
                steps=[
                    WorkflowStep(step_id="step1", tool_name="tool_a", arguments={"arg": "{step1.result}"})
                ]
            ),
        )
        res1 = self.validator.validate(tool_self_ref)
        self.assertFalse(res1.is_valid)
        self.assertTrue(any("Circular reference" in e for e in res1.errors))

        # Step 1 referencing future Step 2 output
        tool_forward_ref = CustomTool(
            name="forward_ref_tool",
            description="Step 1 references future step 2",
            tool_type=CustomToolType.WORKFLOW,
            workflow_config=WorkflowConfig(
                steps=[
                    WorkflowStep(step_id="step1", tool_name="tool_a", arguments={"arg": "{step2.result}"}),
                    WorkflowStep(step_id="step2", tool_name="tool_b", arguments={}),
                ]
            ),
        )
        res2 = self.validator.validate(tool_forward_ref)
        self.assertFalse(res2.is_valid)
        self.assertTrue(any("Invalid placeholder reference" in e for e in res2.errors))

    def test_valid_workflow_passes_validation(self) -> None:
        tool = CustomTool(
            name="valid_flow",
            description="Valid two-step workflow",
            tool_type=CustomToolType.WORKFLOW,
            parameters=[ToolParameter(name="topic", type="string", description="Topic", required=True)],
            workflow_config=WorkflowConfig(
                steps=[
                    WorkflowStep(step_id="step1", tool_name="search_web", arguments={"query": "{topic}"}),
                    WorkflowStep(step_id="step2", tool_name="format_text", arguments={"text": "{step1.result}"}),
                ],
                output_mapping="{step2.result}",
            ),
        )
        res = self.validator.validate(tool)
        self.assertTrue(res.is_valid, f"Validation errors: {res.errors}")


if __name__ == "__main__":
    unittest.main()
