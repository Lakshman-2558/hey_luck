"""Tests verifying Planner, AgentOrchestrator, ChatOrchestrator, MemoryExtractor, and Classifier provider independence."""

import json
import unittest
from unittest.mock import MagicMock
from pydantic import BaseModel

from backend.agent.agent_orchestrator import AgentOrchestrator
from backend.agent.goal_model import Goal
from backend.agent.planner import GeneratedPlanPayload, Planner
from backend.ai.base import AIProvider
from backend.ai.types import ProviderType
from backend.memory.extraction.classifier import MemoryClassifier
from backend.memory.extraction.memory_extractor import MemoryExtractor
from backend.memory.managers.chat_orchestrator import ChatOrchestrator


class MockLocalAI(AIProvider):
    """A purely mock local AI provider."""

    @property
    def provider_type(self) -> ProviderType:
        return ProviderType.LOCAL

    @property
    def provider_name(self) -> str:
        return "custom_local_llm"

    @property
    def model_name(self) -> str:
        return "mistral-7b-custom"

    def is_available(self) -> bool:
        return True

    def generate_reply(self, message, history=None, memory_brief=None, tools=None):
        return f"Local response to: {message}", []

    def generate_reply_stream(self, message, history=None, memory_brief=None):
        yield f"Local stream: {message}"

    def generate_structured(self, prompt, response_schema):
        if "Decompose this goal" in prompt:
            return json.dumps({
                "reasoning": "Plan built with local provider",
                "steps": [
                    {
                        "description": "Get current time",
                        "tool_name": "get_time",
                        "arguments": {},
                        "dependencies": [],
                    }
                ],
            })
        # Default for memory extraction
        return json.dumps({
            "should_save": True,
            "category": "preferences",
            "key": "favorite_food",
            "content": {"pref_key": "food", "value": "dosa"},
            "priority": 5,
            "confidence": 0.95,
            "reason": "Explicit preference detected by custom local provider",
        })


class TestProviderIndependence(unittest.TestCase):
    def setUp(self):
        self.mock_provider = MockLocalAI()

    def test_planner_provider_independence(self):
        """Planner operates using custom local provider without vendor dependencies."""
        planner = Planner(ai_provider=self.mock_provider)
        goal = Goal(description="Tell me the time")
        plan = planner.create_plan(goal)

        self.assertIsNotNone(plan)
        self.assertEqual(len(plan.steps), 1)
        self.assertEqual(plan.steps[0].tool_name, "get_time")

    def test_agent_orchestrator_provider_independence(self):
        """AgentOrchestrator executes goals and synthesizes response with custom provider."""
        orchestrator = AgentOrchestrator(ai_provider=self.mock_provider)
        voice_text, goal, plan = orchestrator.process_goal_request("Tell me the time")

        self.assertIsNotNone(plan)
        self.assertIn("Local response", voice_text)

    def test_memory_extractor_provider_independence(self):
        """MemoryExtractor extracts structured memories using custom provider."""
        extractor = MemoryExtractor(ai_provider=self.mock_provider)
        result = extractor.extract("I love eating dosa")

        self.assertTrue(result.should_save)
        self.assertEqual(result.category, "preferences")
        self.assertEqual(result.key, "favorite_food")

    def test_memory_classifier_provider_independence(self):
        """MemoryClassifier passes through rule engine to custom provider."""
        classifier = MemoryClassifier(ai_provider=self.mock_provider)
        result = classifier.classify_utterance("I love eating dosa")

        self.assertTrue(result.should_save)
        self.assertEqual(result.source, "ai")

    def test_chat_orchestrator_provider_independence(self):
        """ChatOrchestrator manages conversation turn using custom provider."""
        chat_orchestrator = ChatOrchestrator(ai_provider=self.mock_provider)
        reply = chat_orchestrator.handle("Hello Luck")

        self.assertIn("Local response", reply)

    def test_chat_orchestrator_streaming_independence(self):
        """ChatOrchestrator streams chunks from custom provider."""
        chat_orchestrator = ChatOrchestrator(ai_provider=self.mock_provider)
        chunks = list(chat_orchestrator.handle_stream("Hi"))

        self.assertTrue(len(chunks) > 0)
        self.assertIn("Local stream", chunks[0])


if __name__ == "__main__":
    unittest.main()
