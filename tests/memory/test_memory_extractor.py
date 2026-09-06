import unittest
from unittest.mock import MagicMock

from backend.memory.extraction.memory_extractor import MemoryExtractor
from backend.memory.models.schemas import ClassificationResult, MemoryCategory, TaskPayload
from backend.services.gemini_service import GeminiService, GeminiServiceError


class TestMemoryExtractor(unittest.TestCase):
    """Test suite for AI-assisted MemoryExtractor, verifying structured outputs and mocks."""

    def setUp(self) -> None:
        self.mock_gemini = MagicMock(spec=GeminiService)
        self.extractor = MemoryExtractor(gemini_service=self.mock_gemini)

    def test_extract_happy_path_task(self) -> None:
        """Verify successful parsing of TaskPayload returned by mocked Gemini Service."""
        # 1. Mock output string returned by Gemini Service (must be valid JSON matching ClassificationResult properties)
        mock_response = (
            '{"should_save": true, '
            '"category": "tasks", '
            '"key": "test_task", '
            '"content": {"title": "Buy milk", "status": "pending"}, '
            '"priority": 3, '
            '"confidence": 0.95, '
            '"reason": "User declared a task"}'
        )
        self.mock_gemini.generate_structured.return_value = mock_response

        res = self.extractor.extract("Remember to buy milk.")

        self.mock_gemini.generate_structured.assert_called_once()
        self.assertTrue(res.should_save)
        self.assertEqual(res.category, MemoryCategory.TASKS)
        self.assertEqual(res.key, "test_task")
        self.assertTrue(isinstance(res.content, TaskPayload))
        self.assertEqual(res.content.title, "Buy milk")
        self.assertEqual(res.priority, 3)
        self.assertAlmostEqual(res.confidence, 0.95)
        self.assertEqual(res.source, "ai")

    def test_extract_graceful_failure_invalid_json(self) -> None:
        """Verify that when Gemini returns malformed JSON, extract() does not crash and returns fallback."""
        self.mock_gemini.generate_structured.return_value = "invalid-json-response"

        res = self.extractor.extract("This will trigger a parsing error.")

        # Should return a safe fallback should_save=False
        self.assertFalse(res.should_save)
        self.assertEqual(res.source, "ai")
        self.assertTrue("AI extraction failure" in res.reason or "Extraction failure" in res.reason)

    def test_extract_graceful_failure_api_exception(self) -> None:
        """Verify that when Gemini Service raises an error, extract() handles it safely without crashing."""
        self.mock_gemini.generate_structured.side_effect = GeminiServiceError("Quota exceeded")

        res = self.extractor.extract("This will trigger a service exception.")

        self.assertFalse(res.should_save)
        self.assertEqual(res.source, "ai")
        self.assertTrue("AI extraction failure" in res.reason or "Extraction failure" in res.reason)


if __name__ == "__main__":
    unittest.main()
