"""Unit tests for Word and PowerPoint tools with post-condition verification."""

import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from backend.tools.execution_context import ExecutionContext
from backend.tools.task_verifier import TaskVerifier
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import ToolRequest
from backend.tools.tools import register_default_tools
from backend.tools.tools.document_tools import (
    create_powerpoint_presentation_handler,
    create_word_document_handler,
    powerpoint_add_slide_handler,
    powerpoint_delete_slide_handler,
    powerpoint_edit_slide_handler,
    powerpoint_save_presentation_handler,
    powerpoint_select_slide_handler,
    word_insert_text_handler,
    word_replace_text_handler,
    word_save_document_handler,
    word_select_text_handler,
)


class TestDocumentTools(unittest.TestCase):
    def setUp(self):
        ExecutionContext.reset_instance()
        self.registry = register_default_tools(ToolRegistry())
        self.executor = ToolExecutor(registry=self.registry)
        self.temp_dir = tempfile.mkdtemp()

    def tearDown(self):
        ExecutionContext.reset_instance()
        import shutil
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    # -------------------------------------------------------------
    # WORD TESTS
    # -------------------------------------------------------------
    @patch("backend.tools.tools.document_tools._get_or_create_word_app")
    def test_create_word_document_success(self, mock_get_word):
        mock_word = MagicMock()
        mock_doc = MagicMock()
        mock_doc.Name = "TestDocument.docx"
        mock_word.Documents.Count = 1
        mock_word.Documents.Add.return_value = mock_doc
        mock_get_word.return_value = mock_word

        res = create_word_document_handler()
        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        self.assertIn("TestDocument.docx", res.result)
        self.assertEqual(ExecutionContext.get_instance().get_word_document(), mock_doc)

    @patch("backend.tools.tools.document_tools._get_or_create_word_app")
    def test_word_insert_text_and_verify_content(self, mock_get_word):
        mock_word = MagicMock()
        mock_doc = MagicMock()
        mock_doc.Name = "TestDocument.docx"
        mock_doc.Content.Text = "Hello World"
        mock_word.Documents.Count = 1
        mock_word.ActiveDocument = mock_doc
        mock_get_word.return_value = mock_word
        ExecutionContext.get_instance().set_word_document(mock_doc)

        res = word_insert_text_handler(text="Hello World")
        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        self.assertIn("Inserted text", res.result)
        mock_word.Selection.TypeText.assert_called_with("Hello World")

    @patch("backend.tools.tools.document_tools._get_or_create_word_app")
    def test_word_select_text(self, mock_get_word):
        mock_word = MagicMock()
        mock_sel = MagicMock()
        mock_sel.Find.Execute.return_value = True
        mock_sel.Text = "Hello"
        mock_word.Selection = mock_sel
        mock_get_word.return_value = mock_word

        res = word_select_text_handler(text="Hello")
        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        self.assertIn("Selected text 'Hello'", res.result)

    @patch("backend.tools.tools.document_tools._get_or_create_word_app")
    def test_word_replace_text(self, mock_get_word):
        mock_word = MagicMock()
        mock_doc = MagicMock()
        mock_doc.Content.Text = "Replaced text content"
        mock_doc.Content.Find.Execute.return_value = True
        mock_word.ActiveDocument = mock_doc
        mock_get_word.return_value = mock_word

        res = word_replace_text_handler(find_text="Old", replace_text="Replaced text content")
        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        self.assertIn("Replaced 'Old' with 'Replaced text content'", res.result)

    @patch("backend.tools.tools.document_tools._get_or_create_word_app")
    def test_word_save_document_to_file(self, mock_get_word):
        mock_word = MagicMock()
        mock_doc = MagicMock()
        mock_word.ActiveDocument = mock_doc
        mock_get_word.return_value = mock_word

        save_path = os.path.join(self.temp_dir, "saved_doc.docx")
        with open(save_path, "w") as f:
            f.write("mock docx content")

        res = word_save_document_handler(file_path=save_path)
        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        mock_doc.SaveAs2.assert_called_with(save_path)
        self.assertEqual(ExecutionContext.get_instance().get_saved_file_path(), save_path)

    # -------------------------------------------------------------
    # POWERPOINT TESTS
    # -------------------------------------------------------------
    @patch("backend.tools.tools.document_tools._get_or_create_ppt_app")
    def test_create_powerpoint_presentation_with_slides(self, mock_get_ppt):
        mock_ppt = MagicMock()
        mock_pres = MagicMock()
        mock_pres.Name = "Presentation1"
        mock_pres.Slides.Count = 3
        mock_ppt.Presentations.Add.return_value = mock_pres
        mock_get_ppt.return_value = mock_ppt

        res = create_powerpoint_presentation_handler(slide_count=3)
        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        self.assertIn("3 slide(s)", res.result)
        self.assertEqual(ExecutionContext.get_instance().get_ppt_presentation(), mock_pres)

    @patch("backend.tools.tools.document_tools._get_or_create_ppt_app")
    def test_powerpoint_add_slide(self, mock_get_ppt):
        mock_ppt = MagicMock()
        mock_pres = MagicMock()
        mock_pres.Slides.Count = 1
        mock_slide = MagicMock()
        mock_shape = MagicMock()
        mock_shape.HasTextFrame = True
        mock_shape.TextFrame.HasText = True
        mock_shape.TextFrame.TextRange.Text = "AI Overview"
        mock_shapes = MagicMock()
        mock_shapes.__iter__.return_value = [mock_shape]
        mock_shapes.Title = mock_shape
        mock_slide.Shapes = mock_shapes

        def add_slide_side_effect(idx, layout):
            mock_pres.Slides.Count = 2
            return mock_slide

        mock_pres.Slides.Add.side_effect = add_slide_side_effect
        mock_pres.Slides.return_value = mock_slide
        mock_ppt.ActivePresentation = mock_pres
        mock_get_ppt.return_value = mock_ppt
        ExecutionContext.get_instance().set_ppt_presentation(mock_pres)

        res = powerpoint_add_slide_handler(layout="title_and_content", title="AI Overview", body="Introduction")
        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        self.assertIn("Added slide 2", res.result)

    @patch("backend.tools.tools.document_tools._get_or_create_ppt_app")
    def test_powerpoint_select_slide(self, mock_get_ppt):
        mock_ppt = MagicMock()
        mock_pres = MagicMock()
        mock_pres.Slides.Count = 3
        mock_slide = MagicMock()
        mock_pres.Slides.return_value = mock_slide
        mock_ppt.ActivePresentation = mock_pres
        mock_get_ppt.return_value = mock_ppt
        ExecutionContext.get_instance().set_ppt_presentation(mock_pres)

        res = powerpoint_select_slide_handler(slide_index=2)
        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        mock_slide.Select.assert_called_once()
        self.assertEqual(ExecutionContext.get_instance().get_active_slide_index(), 2)

    @patch("backend.tools.tools.document_tools._get_or_create_ppt_app")
    def test_powerpoint_edit_slide(self, mock_get_ppt):
        mock_ppt = MagicMock()
        mock_pres = MagicMock()
        mock_pres.Slides.Count = 3
        mock_slide = MagicMock()
        mock_shape = MagicMock()
        mock_shape.HasTextFrame = True
        mock_shape.TextFrame.HasText = True
        mock_shape.TextFrame.TextRange.Text = "Updated AI Title"
        mock_shapes = MagicMock()
        mock_shapes.__iter__.return_value = [mock_shape]
        mock_shapes.Title = mock_shape
        mock_slide.Shapes = mock_shapes
        mock_pres.Slides.return_value = mock_slide
        mock_ppt.ActivePresentation = mock_pres
        mock_get_ppt.return_value = mock_ppt
        ExecutionContext.get_instance().set_ppt_presentation(mock_pres)

        res = powerpoint_edit_slide_handler(slide_index=1, title="Updated AI Title")
        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        self.assertIn("Updated slide 1", res.result)

    @patch("backend.tools.tools.document_tools._get_or_create_ppt_app")
    def test_powerpoint_delete_slide(self, mock_get_ppt):
        mock_ppt = MagicMock()
        mock_pres = MagicMock()
        mock_pres.Slides.Count = 3
        mock_slide = MagicMock()

        def delete_side_effect():
            mock_pres.Slides.Count = 2

        mock_slide.Delete.side_effect = delete_side_effect
        mock_pres.Slides.return_value = mock_slide
        mock_ppt.ActivePresentation = mock_pres
        mock_get_ppt.return_value = mock_ppt
        ExecutionContext.get_instance().set_ppt_presentation(mock_pres)

        res = powerpoint_delete_slide_handler(slide_index=2)
        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        mock_slide.Delete.assert_called_once()

    @patch("backend.tools.tools.document_tools._get_or_create_ppt_app")
    def test_powerpoint_save_presentation(self, mock_get_ppt):
        mock_ppt = MagicMock()
        mock_pres = MagicMock()
        mock_ppt.ActivePresentation = mock_pres
        mock_get_ppt.return_value = mock_ppt
        ExecutionContext.get_instance().set_ppt_presentation(mock_pres)

        save_path = os.path.join(self.temp_dir, "test_presentation.pptx")
        with open(save_path, "w") as f:
            f.write("mock pptx content")

        res = powerpoint_save_presentation_handler(file_path=save_path)
        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        mock_pres.SaveAs.assert_called_with(save_path)
        self.assertEqual(ExecutionContext.get_instance().get_saved_file_path(), save_path)

    # -------------------------------------------------------------
    # ToolExecutor Gateway Verification
    # -------------------------------------------------------------
    @patch("backend.tools.tools.document_tools._get_or_create_word_app")
    def test_tool_executor_executes_word_tool(self, mock_get_word):
        mock_word = MagicMock()
        mock_doc = MagicMock()
        mock_doc.Name = "GatewayWord.docx"
        mock_word.Documents.Count = 1
        mock_word.Documents.Add.return_value = mock_doc
        mock_get_word.return_value = mock_word

        req = ToolRequest(tool_name="create_word_document", arguments={})
        result = self.executor.execute(req)
        self.assertTrue(result.success)
        self.assertTrue(result.verified)
        self.assertIn("GatewayWord.docx", result.result)

    @patch("backend.tools.tools.document_tools._get_or_create_ppt_app")
    def test_powerpoint_edit_slide_auto_appends_missing_slides(self, mock_get_ppt):
        """When slide_index exceeds current count, handler automatically appends missing slides."""
        mock_ppt = MagicMock()
        mock_pres = MagicMock()
        mock_pres.Slides.Count = 1
        mock_slide = MagicMock()
        mock_pres.Slides.return_value = mock_slide
        mock_pres.Slides.Add.side_effect = lambda idx, layout: mock_slide
        mock_ppt.ActivePresentation = mock_pres
        mock_get_ppt.return_value = mock_ppt

        res = powerpoint_edit_slide_handler(slide_index=3, title="Slide 3 Title", body="Slide 3 Body")
        self.assertTrue(res.success)
        self.assertEqual(res.metadata.get("slide_index"), 3)

    @patch("backend.tools.tools.document_tools._get_or_create_ppt_app")
    def test_powerpoint_edit_slide_in_background_thread(self, mock_get_ppt):
        """Verify tool execution runs cleanly inside an isolated worker thread."""
        import concurrent.futures

        mock_ppt = MagicMock()
        mock_pres = MagicMock()
        mock_pres.Slides.Count = 3
        mock_slide = MagicMock()
        mock_pres.Slides.return_value = mock_slide
        mock_ppt.ActivePresentation = mock_pres
        mock_get_ppt.return_value = mock_ppt

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(powerpoint_edit_slide_handler, slide_index=2, title="AI Background Thread")
            res = future.result()

        self.assertTrue(res.success)


if __name__ == "__main__":
    unittest.main()
