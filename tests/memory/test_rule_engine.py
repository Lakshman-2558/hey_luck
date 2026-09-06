import unittest

from backend.memory.extraction.rule_engine import pre_screen


class TestRuleEngine(unittest.TestCase):
    """Test suite for local NLU rule pre-screening."""

    def test_greetings_ignored(self) -> None:
        """Greetings should return should_save=False withGreeting Ignored reason."""
        inputs = ["Hello", "hi", "hey!", "good morning", "yo.", "Hola"]
        for val in inputs:
            res = pre_screen(val)
            self.assertIsNotNone(res)
            self.assertFalse(res.should_save)
            self.assertEqual(res.reason, "Greeting ignored")
            self.assertEqual(res.source, "rule")

    def test_gratitude_ignored(self) -> None:
        """Gratitude statement should return should_save=False."""
        inputs = ["Thanks", "thank you", "thank you very much!", "tanks"]
        for val in inputs:
            res = pre_screen(val)
            self.assertIsNotNone(res)
            self.assertFalse(res.should_save)
            self.assertEqual(res.reason, "Gratitude statement ignored")

    def test_acknowledgements_ignored(self) -> None:
        """Simple affirmations and acknowledgements should be ignored."""
        inputs = ["ok", "okay", "yes", "no", "sure", "fine", "cool", "great"]
        for val in inputs:
            res = pre_screen(val)
            self.assertIsNotNone(res)
            self.assertFalse(res.should_save)
            self.assertEqual(res.reason, "Simple acknowledgement ignored")

    def test_temporary_queries_ignored(self) -> None:
        """Time requests and command jokes should be ignored."""
        inputs = ["what time is it", "tell me a joke.", "what is the date"]
        for val in inputs:
            res = pre_screen(val)
            self.assertIsNotNone(res)
            self.assertFalse(res.should_save)
            self.assertEqual(res.reason, "Temporary query ignored")

    def test_ambiguous_sentences_fall_through(self) -> None:
        """Complex/ambiguous sentences must return None, falling through to AI extraction."""
        inputs = [
            "My name is Lakshman.",
            "I prefer Python over Java.",
            "No, my name is Ravi.",
            "Yes, I want to learn machine learning.",
            "Thanks for the tip, my favorite IDE is VS Code.",
        ]
        for val in inputs:
            res = pre_screen(val)
            self.assertIsNone(res)


if __name__ == "__main__":
    unittest.main()
