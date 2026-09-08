"""End-to-end tests for the 7 real task workflows verifying actual requested outcomes."""

import unittest
from unittest.mock import MagicMock, patch

from backend.agent.agent_executor import AgentExecutor
from backend.agent.goal_model import Goal
from backend.agent.planner import Planner
from backend.services.gemini_service import GeminiService
from backend.tools.execution_context import ExecutionContext
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import ToolRequest
from backend.tools.tools import register_default_tools


class TestRealTaskFlows(unittest.TestCase):
    def setUp(self):
        ExecutionContext.reset_instance()
        self.mock_gemini = MagicMock(spec=GeminiService)
        # Force rule planner fallback for deterministic testing of task flows
        self.mock_gemini.generate_structured.side_effect = RuntimeError("Rule fallback mode")
        self.registry = register_default_tools(ToolRegistry())
        self.planner = Planner(gemini_service=self.mock_gemini, tool_registry=self.registry)
        self.tool_executor = ToolExecutor(registry=self.registry)
        self.agent_executor = AgentExecutor(tool_executor=self.tool_executor)

    def tearDown(self):
        ExecutionContext.reset_instance()

    # -------------------------------------------------------------
    # 1. Open Word and type Hello World
    # -------------------------------------------------------------
    @patch("backend.tools.tools.document_tools._get_or_create_word_app")
    def test_flow_1_open_word_and_type_hello_world(self, mock_get_word):
        mock_word = MagicMock()
        mock_doc = MagicMock()
        mock_doc.Name = "Document1"
        mock_doc.Content.Text = "Hello World"
        mock_word.Documents.Count = 1
        mock_word.Documents.Add.return_value = mock_doc
        mock_word.ActiveDocument = mock_doc
        mock_get_word.return_value = mock_word

        goal = Goal(description="Open Word and type Hello World")
        plan = self.planner.create_plan(goal)

        # 1. Verify multi-step decomposition
        self.assertEqual(len(plan.steps), 2)
        self.assertEqual(plan.steps[0].tool_name, "create_word_document")
        self.assertEqual(plan.steps[1].tool_name, "word_insert_text")
        self.assertEqual(plan.steps[1].arguments.get("text"), "Hello World")
        self.assertIn("step_1", plan.steps[1].dependencies)

        # 2. Execute plan and verify actual document outcome
        summary = self.agent_executor.execute_plan(goal, plan)
        self.assertTrue(summary.success)
        self.assertTrue(plan.is_successful())
        self.assertTrue(plan.steps[0].result.verified)
        self.assertTrue(plan.steps[1].result.verified)
        mock_word.Selection.TypeText.assert_called_with("Hello World")

    # -------------------------------------------------------------
    # 2. Create a blank PowerPoint with 3 slides
    # -------------------------------------------------------------
    @patch("backend.tools.tools.document_tools._get_or_create_ppt_app")
    def test_flow_2_create_blank_powerpoint_with_3_slides(self, mock_get_ppt):
        mock_ppt = MagicMock()
        mock_pres = MagicMock()
        mock_pres.Name = "Presentation1"
        mock_pres.Slides.Count = 3
        mock_ppt.Presentations.Add.return_value = mock_pres
        mock_get_ppt.return_value = mock_ppt

        goal = Goal(description="Create a blank PowerPoint with 3 slides")
        plan = self.planner.create_plan(goal)

        self.assertEqual(len(plan.steps), 1)
        self.assertEqual(plan.steps[0].tool_name, "create_powerpoint_presentation")
        self.assertEqual(plan.steps[0].arguments.get("slide_count"), 3)

        summary = self.agent_executor.execute_plan(goal, plan)
        self.assertTrue(summary.success)
        self.assertTrue(plan.steps[0].result.verified)
        self.assertEqual(plan.steps[0].result.metadata.get("slides_count"), 3)

    # -------------------------------------------------------------
    # 3. Create a PowerPoint with 3 slides about AI
    # -------------------------------------------------------------
    @patch("backend.tools.tools.document_tools._get_or_create_ppt_app")
    def test_flow_3_create_powerpoint_with_3_slides_about_ai(self, mock_get_ppt):
        mock_ppt = MagicMock()
        mock_pres = MagicMock()
        mock_pres.Slides.Count = 1

        mock_slide1 = MagicMock()
        mock_slide2 = MagicMock()
        mock_slide3 = MagicMock()

        # Shapes text setups for verification
        s1_title = MagicMock()
        s1_title.HasTextFrame = True
        s1_title.TextFrame.HasText = True
        s1_title.TextFrame.TextRange.Text = "Artificial Intelligence"
        mock_slide1.Shapes = MagicMock()
        mock_slide1.Shapes.__iter__.return_value = [s1_title]
        mock_slide1.Shapes.Title = s1_title

        s2_title = MagicMock()
        s2_title.HasTextFrame = True
        s2_title.TextFrame.HasText = True
        s2_title.TextFrame.TextRange.Text = "Key Applications of Artificial Intelligence"
        mock_slide2.Shapes = MagicMock()
        mock_slide2.Shapes.__iter__.return_value = [s2_title]
        mock_slide2.Shapes.Title = s2_title

        s3_title = MagicMock()
        s3_title.HasTextFrame = True
        s3_title.TextFrame.HasText = True
        s3_title.TextFrame.TextRange.Text = "Future Horizons of Artificial Intelligence"
        mock_slide3.Shapes = MagicMock()
        mock_slide3.Shapes.__iter__.return_value = [s3_title]
        mock_slide3.Shapes.Title = s3_title

        slide_list = [mock_slide1, mock_slide2, mock_slide3]

        def get_slide(idx):
            return slide_list[idx - 1]

        mock_pres.Slides.side_effect = get_slide
        mock_pres.Slides.return_value = mock_slide1

        def add_slide_effect(idx, layout):
            mock_pres.Slides.Count = idx
            return slide_list[idx - 1]

        mock_pres.Slides.Add.side_effect = add_slide_effect
        mock_ppt.Presentations.Add.return_value = mock_pres
        mock_ppt.ActivePresentation = mock_pres
        mock_get_ppt.return_value = mock_ppt

        goal = Goal(description="Create a PowerPoint with 3 slides about AI")
        plan = self.planner.create_plan(goal)

        # Multi-step generation: create_powerpoint_presentation, edit slide 1, add slide 2, add slide 3
        self.assertEqual(len(plan.steps), 4)
        self.assertEqual(plan.steps[0].tool_name, "create_powerpoint_presentation")
        self.assertEqual(plan.steps[1].tool_name, "powerpoint_edit_slide")
        self.assertEqual(plan.steps[2].tool_name, "powerpoint_add_slide")
        self.assertEqual(plan.steps[3].tool_name, "powerpoint_add_slide")

        summary = self.agent_executor.execute_plan(goal, plan)
        self.assertTrue(summary.success)
        self.assertTrue(all(s.result.verified for s in plan.steps))

    # -------------------------------------------------------------
    # 4. Open YouTube and play specific video
    # -------------------------------------------------------------
    @patch("backend.tools.tools.browser_tools.resolve_youtube_video_id", return_value="test_vid_123")
    @patch("webbrowser.open", return_value=True)
    @patch("pyautogui.press")
    def test_flow_4_open_youtube_and_play_video(self, mock_press, mock_open, mock_resolve):
        goal = Goal(description="Open YouTube and play Bohemian Rhapsody")
        plan = self.planner.create_plan(goal)

        self.assertEqual(len(plan.steps), 1)
        self.assertEqual(plan.steps[0].tool_name, "search_youtube_and_play")
        self.assertIn("Bohemian Rhapsody", plan.steps[0].arguments.get("query"))

        summary = self.agent_executor.execute_plan(goal, plan)
        # Without observable hardware audio signal, returns opened but unverified
        self.assertFalse(summary.success)
        self.assertEqual(plan.steps[0].result.metadata.get("status"), "opened but playback not verified")
        self.assertTrue(plan.steps[0].result.metadata.get("video_opened"))
        self.assertTrue(plan.steps[0].result.metadata.get("play_action_sent"))

    # -------------------------------------------------------------
    # 5. Search Amazon for a wireless mouse
    # -------------------------------------------------------------
    @patch("webbrowser.open", return_value=True)
    def test_flow_5_search_amazon_for_wireless_mouse(self, mock_open):
        goal = Goal(description="Search Amazon for a wireless mouse")
        plan = self.planner.create_plan(goal)

        self.assertEqual(len(plan.steps), 1)
        self.assertEqual(plan.steps[0].tool_name, "search_amazon")
        self.assertIn("wireless mouse", plan.steps[0].arguments.get("query"))

        req = plan.steps[0]
        res = self.tool_executor.execute(
            ToolRequest(tool_name=req.tool_name, arguments=req.arguments)
        )
        self.assertTrue(res.success)
        self.assertIn("wireless mouse", res.metadata.get("query"))
        mock_open.assert_called_once()

    # -------------------------------------------------------------
    # 6. Open Google Maps and get directions to Vijayawada
    # -------------------------------------------------------------
    @patch("webbrowser.open", return_value=True)
    def test_flow_6_google_maps_directions_to_vijayawada(self, mock_open):
        goal = Goal(description="Open Google Maps and get directions from current location to Vijayawada")
        plan = self.planner.create_plan(goal)

        self.assertEqual(len(plan.steps), 1)
        self.assertEqual(plan.steps[0].tool_name, "open_google_maps_directions")
        self.assertIn("Vijayawada", plan.steps[0].arguments.get("destination"))
        self.assertEqual(plan.steps[0].arguments.get("origin"), "Current Location")

        req = plan.steps[0]
        res = self.tool_executor.execute(
            ToolRequest(tool_name=req.tool_name, arguments=req.arguments)
        )
        self.assertTrue(res.success)
        self.assertIn("Vijayawada", res.result)
        mock_open.assert_called_once()

    # -------------------------------------------------------------
    # 7. Close PowerPoint
    # -------------------------------------------------------------
    @patch("pygetwindow.getAllWindows", return_value=[])
    def test_flow_7_close_powerpoint(self, mock_windows):
        goal = Goal(description="Close PowerPoint")
        plan = self.planner.create_plan(goal)

        self.assertEqual(len(plan.steps), 1)
        self.assertEqual(plan.steps[0].tool_name, "close_application")
        self.assertEqual(plan.steps[0].arguments.get("application"), "powerpoint")

        req = plan.steps[0]
        self.assertEqual(req.tool_name, "close_application")
        self.assertEqual(req.arguments.get("application"), "powerpoint")
        res = self.tool_executor.execute(
            ToolRequest(tool_name=req.tool_name, arguments=req.arguments)
        )
        self.assertEqual(res.tool_name, "close_application")


if __name__ == "__main__":
    unittest.main()
