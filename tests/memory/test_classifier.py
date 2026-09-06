import unittest
from unittest.mock import MagicMock

from backend.memory.extraction.classifier import MemoryClassifier
from backend.memory.extraction.memory_extractor import MemoryExtractor
from backend.memory.models.schemas import ClassificationResult


class TestMemoryClassifier(unittest.TestCase):
    """Test suite for the hybrid MemoryClassifier orchestrator."""

    def setUp(self) -> None:
        self.classifier = MemoryClassifier()
        # Mock the underlying AI extractor to inspect orchestration calls
        self.mock_extractor = MagicMock(spec=MemoryExtractor)
        self.classifier._extractor = self.mock_extractor

    def test_greeting_handled_by_rule_engine(self) -> None:
        """Greetings must match rule pre-screens and exit early without calling AI extractor."""
        res = self.classifier.classify_utterance("Hello Hey Luck!")

        self.assertFalse(res.should_save)
        self.assertEqual(res.reason, "Greeting ignored")
        self.assertEqual(res.source, "rule")
        # Ensure AI extractor was never triggered
        self.mock_extractor.extract.assert_not_called()

    def test_complex_sentence_falls_through_to_extractor(self) -> None:
        """Complex sentences must bypass rule pre-screening and call the AI extractor."""
        mock_result = ClassificationResult(
            should_save=True,
            category="personal",
            key="display_name",
            content="Lakshman",
            source="ai",
        )
        self.mock_extractor.extract.return_value = mock_result

        res = self.classifier.classify_utterance("My name is Lakshman.")

        self.mock_extractor.extract.assert_called_once_with("My name is Lakshman.")
        self.assertTrue(res.should_save)
        self.assertEqual(res.category, "personal")
        self.assertEqual(res.content, "Lakshman")
        self.assertEqual(res.source, "ai")


if __name__ == "__main__":
    unittest.main()
