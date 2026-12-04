"""Unit tests for CustomTool data models, schema translation, and permissions."""

import unittest

from backend.tools.custom.models import (
    CustomTool,
    CustomToolOutputSchema,
    CustomToolType,
    HttpActionConfig,
    HttpMethod,
    SystemActionConfig,
    WorkflowConfig,
    WorkflowStep,
)
from backend.tools.tool_schema import PermissionLevel, ToolParameter


class TestCustomToolModels(unittest.TestCase):
    """Tests CustomTool definition models and ToolSchema bridging."""

    def test_http_custom_tool_creation(self) -> None:
        tool = CustomTool(
            name="fetch_weather",
            description="Fetch current weather for a city",
            tool_type=CustomToolType.HTTP_REQUEST,
            parameters=[
                ToolParameter(name="city", type="string", description="City name", required=True)
            ],
            http_config=HttpActionConfig(
                url_template="https://api.weather.com/v1/data?city={city}",
                method=HttpMethod.GET,
            ),
        )
        self.assertEqual(tool.name, "fetch_weather")
        self.assertEqual(tool.tool_type, CustomToolType.HTTP_REQUEST)
        self.assertTrue(tool.is_enabled)
        self.assertEqual(tool.permission_level, PermissionLevel.LOW_RISK)

        # Bridge to ToolSchema
        schema = tool.to_tool_schema()
        self.assertEqual(schema.name, "fetch_weather")
        self.assertEqual(len(schema.parameters), 1)
        self.assertEqual(schema.permission_level, PermissionLevel.LOW_RISK)

    def test_http_mutating_action_escalates_permission(self) -> None:
        # POST/PUT/DELETE should automatically escalate to CONFIRMATION_REQUIRED
        tool = CustomTool(
            name="create_remote_item",
            description="Create item via API",
            tool_type=CustomToolType.HTTP_REQUEST,
            parameters=[
                ToolParameter(name="item_name", type="string", description="Name", required=True)
            ],
            http_config=HttpActionConfig(
                url_template="https://api.example.com/items",
                method=HttpMethod.POST,
                body_template={"name": "{item_name}"},
            ),
        )
        schema = tool.to_tool_schema()
        self.assertEqual(schema.permission_level, PermissionLevel.CONFIRMATION_REQUIRED)

    def test_explicit_requires_confirmation_flag(self) -> None:
        tool = CustomTool(
            name="safe_action",
            description="Safe action but user wants confirmation",
            tool_type=CustomToolType.SYSTEM_ACTION,
            requires_confirmation=True,
            system_config=SystemActionConfig(action_type="system_info"),
        )
        schema = tool.to_tool_schema()
        self.assertEqual(schema.permission_level, PermissionLevel.CONFIRMATION_REQUIRED)

    def test_workflow_custom_tool_model(self) -> None:
        step1 = WorkflowStep(
            step_id="search_step",
            tool_name="search_web",
            arguments={"query": "{query}"},
            stop_on_failure=True,
        )
        step2 = WorkflowStep(
            step_id="save_step",
            tool_name="create_file",
            arguments={"path": "search.txt", "content": "{search_step.result}"},
            stop_on_failure=True,
        )
        tool = CustomTool(
            name="research_and_save",
            description="Search web and save output to disk",
            tool_type=CustomToolType.WORKFLOW,
            parameters=[
                ToolParameter(name="query", type="string", description="Search query", required=True)
            ],
            workflow_config=WorkflowConfig(
                steps=[step1, step2],
                output_mapping="{save_step.result}",
            ),
        )
        self.assertEqual(len(tool.workflow_config.steps), 2)
        schema = tool.to_tool_schema()
        self.assertEqual(schema.name, "research_and_save")

        # Check Gemini function declaration generation
        gemini_decl = schema.to_gemini_declaration()
        self.assertEqual(gemini_decl["name"], "research_and_save")
        self.assertIn("query", gemini_decl["parameters"]["properties"])

    def test_custom_tool_output_schema(self) -> None:
        out_schema = CustomToolOutputSchema(
            type="object",
            description="Weather details",
            properties={"temp": {"type": "number"}, "condition": {"type": "string"}},
        )
        tool = CustomTool(
            name="get_weather_typed",
            description="Typed weather",
            tool_type=CustomToolType.HTTP_REQUEST,
            output_schema=out_schema,
            http_config=HttpActionConfig(url_template="https://api.example.com/weather"),
        )
        self.assertIsNotNone(tool.output_schema)
        self.assertEqual(tool.output_schema.properties["temp"]["type"], "number")


if __name__ == "__main__":
    unittest.main()
