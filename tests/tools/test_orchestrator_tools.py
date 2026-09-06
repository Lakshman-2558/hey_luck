"""Unit tests for ChatOrchestrator integration with Tool Engine."""

import unittest
from unittest.mock import MagicMock

from backend.memory.managers.chat_orchestrator import ChatOrchestrator
from backend.services.gemini_service import GeminiService
from backend.tools.permission_manager import PermissionManager
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import PermissionLevel, ToolResult, ToolSchema
from backend.tools.tools import register_default_tools


class TestOrchestratorTools(unittest.TestCase):
    def setUp(self):
        self.mock_gemini = MagicMock(spec=GeminiService)
        self.registry = ToolRegistry()
        register_default_tools(self.registry)
        self.executor = ToolExecutor(
            registry=self.registry,
            permission_manager=PermissionManager(),
        )

        self.orchestrator = ChatOrchestrator(
            gemini_service=self.mock_gemini,
            tool_registry=self.registry,
            tool_executor=self.executor,
        )

    def test_tool_execution_flow(self):
        # 1. First Gemini response returns a tool call request for get_time
        self.mock_gemini.generate_reply.side_effect = [
            (None, [{"name": "get_time", "args": {}}]),  # Gemini requests get_time
            ("The current time is 10:40 AM.", []),       # Gemini synthesizes answer
        ]

        reply = self.orchestrator.handle("What time is it?")

        self.assertEqual(reply, "The current time is 10:40 AM.")
        self.assertEqual(self.mock_gemini.generate_reply.call_count, 2)

    def test_confirmation_required_flow(self):
        # Gemini requests delete_file
        self.mock_gemini.generate_reply.return_value = (
            None,
            [{"name": "delete_file", "args": {"path": "notes.txt"}}],
        )

        # Unconfirmed turn
        reply_unconfirmed = self.orchestrator.handle("Delete notes.txt", confirmed=False)
        self.assertIn("requires your confirmation", reply_unconfirmed)

    def test_direct_conversational_flow(self):
        # Gemini responds directly without calling any tools
        self.mock_gemini.generate_reply.return_value = ("Hello! How can I help you today?", [])

        reply = self.orchestrator.handle("Hello")
        self.assertEqual(reply, "Hello! How can I help you today?")
        self.assertEqual(self.mock_gemini.generate_reply.call_count, 1)

    def test_multi_step_tool_chaining_flow(self):
        # Gemini iteratively calls open_application, then type_text, then synthesizes final reply
        from unittest.mock import patch
        with patch("subprocess.Popen"), patch("pyautogui.write"):
            self.mock_gemini.generate_reply.side_effect = [
                # Turn 1: Gemini calls open_application
                (None, [{"name": "open_application", "args": {"application": "notepad"}}]),
                # Turn 2: Gemini receives open_application success and calls type_text
                (None, [{"name": "type_text", "args": {"text": "Hey Luck user profile"}}]),
                # Turn 3: Gemini receives type_text outcome and summarizes final completion
                ("I opened Notepad and typed your profile information.", []),
            ]

            reply = self.orchestrator.handle("Open Notepad and write something about me")

            self.assertEqual(reply, "I opened Notepad and typed your profile information.")
            self.assertEqual(self.mock_gemini.generate_reply.call_count, 3)
            self.assertEqual(self.orchestrator.last_tools_executed, ["open_application", "type_text"])


if __name__ == "__main__":
    unittest.main()
