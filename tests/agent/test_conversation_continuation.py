"""Tests for Workstream 2: Conversation Loop, TaskState Separation, and Automatic Continuation."""

from __future__ import annotations

import json
import urllib.request
from unittest.mock import MagicMock, patch

import pytest

from backend.agent.task_state import TaskState, TaskStateManager
from backend.memory.managers.chat_orchestrator import ChatOrchestrator, TurnEvaluation
from backend.memory.models.schemas import ClassificationResult
from backend.memory.short_term.session_manager import SessionManager
from backend.memory.storage.storage import MemoryRepository
from backend.security import PrivacyMode, get_security_manager, reset_security_manager
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import PermissionLevel, ToolParameter, ToolRequest, ToolResult, ToolSchema
from backend.tools.tools import register_default_tools
from backend.voice.audio_input import AudioInput
from backend.voice.vad import VoiceActivityDetector
from backend.voice.voice_engine import RealTimeVoiceEngine
from backend.voice.voice_state import VoiceState
from frontend.services.tts_service import TTSService


def _bind_structured_responses(provider, turn_evals: list[TurnEvaluation]) -> None:
    """Route provider.generate_structured calls separately for TurnEvaluation vs ClassificationResult."""
    remaining = list(turn_evals)

    def _side_effect(prompt, response_schema=None, **kwargs):
        if response_schema is TurnEvaluation:
            if remaining:
                return remaining.pop(0).model_dump_json()
            return TurnEvaluation(turn_status="FINAL_ANSWER").model_dump_json()
        return ClassificationResult(should_save=False).model_dump_json()

    provider.generate_structured.side_effect = _side_effect


def _make_orchestrator(provider, *, registry: ToolRegistry | None = None, executor: ToolExecutor | None = None, tmp_path=None):
    reg = registry or register_default_tools(ToolRegistry())
    exe = executor or ToolExecutor(registry=reg)
    repo = MemoryRepository(db_path=tmp_path / "mem.db") if tmp_path else MemoryRepository(db_path=":memory:")
    task_mgr = TaskStateManager()
    session_mgr = SessionManager()
    return ChatOrchestrator(
        ai_provider=provider,
        memory_repository=repo,
        session_manager=session_mgr,
        tool_registry=reg,
        tool_executor=exe,
        task_state_manager=task_mgr,
    )


@pytest.fixture(autouse=True)
def _clean_security():
    reset_security_manager()
    yield
    reset_security_manager()


class TestConversationContinuation:
    """Verify all 8 continuation, state-separation, interruption, and failure scenarios."""

    def test_1_simple_direct_answer_completes_without_extra_calls(self, tmp_path):
        provider = MagicMock()
        provider.generate_reply.return_value = ("Four.", [])
        _bind_structured_responses(provider, [TurnEvaluation(turn_status="FINAL_ANSWER")])

        orch = _make_orchestrator(provider, tmp_path=tmp_path)
        acks: list[str] = []
        reply = orch.handle("What is 2 + 2?", session_id="s1", on_acknowledgment=acks.append)

        assert reply == "Four."
        assert acks == []
        assert orch.get_task_state("s1") == TaskState.COMPLETED
        assert provider.generate_reply.call_count == 1

    def test_2_immediate_tool_call_with_opening_acknowledgment(self, tmp_path):
        provider = MagicMock()
        provider.generate_reply.side_effect = [
            ("Checking the current time for you.", [{"name": "get_time", "args": {}}]),
            ("The current time is 10:30 AM.", []),
        ]

        orch = _make_orchestrator(provider, tmp_path=tmp_path)
        acks: list[str] = []
        reply = orch.handle("Tell me the current time carefully.", session_id="s2", on_acknowledgment=acks.append)

        assert acks == ["Checking the current time for you."]
        assert "get_time" in orch.last_tools_executed
        assert "10:30 AM" in reply
        assert orch.get_task_state("s2") == TaskState.COMPLETED

    def test_3_acknowledgment_only_automatically_continues_and_completes_research(self, tmp_path):
        provider = MagicMock()
        provider.generate_reply.side_effect = [
            # Initial bare acknowledgment without tool calls (the bug!)
            ("Sure, let me look into that.", []),
            # Auto-continuation invokes research_web
            ("", [{"name": "research_web", "args": {"query": "latest AI agent frameworks"}}]),
            # Final synthesized answer after reading tool result
            ("Top AI agent frameworks include LangGraph, AutoGen, and CrewAI.", []),
        ]
        # Structured classifier sees bare acknowledgment, then final answer
        _bind_structured_responses(
            provider,
            [
                TurnEvaluation(
                    turn_status="NEEDS_CONTINUATION",
                    acknowledgment_text="Sure, let me look into that.",
                    reason="Only promised future research without results.",
                )
            ],
        )

        fake_ddg = json.dumps({
            "AbstractText": "Modern AI agent frameworks coordinate tool-using LLM workflows.",
            "AbstractURL": "https://example.org/agents",
            "RelatedTopics": [{"Text": "LangGraph, AutoGen, and CrewAI are widely used."}],
        }).encode("utf-8")

        class _FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return fake_ddg

        orch = _make_orchestrator(provider, tmp_path=tmp_path)
        acks: list[str] = []
        states_during_ack: list[TaskState] = []

        def on_ack(text: str) -> None:
            acks.append(text)
            states_during_ack.append(orch.get_task_state("s3"))

        with patch.object(urllib.request, "urlopen", return_value=_FakeResp()):
            reply = orch.handle(
                "Research the latest AI agent frameworks.",
                session_id="s3",
                on_acknowledgment=on_ack,
            )

        assert acks == ["Sure, let me look into that."]
        assert states_during_ack == [TaskState.RUNNING]
        assert "research_web" in orch.last_tools_executed
        assert "LangGraph" in reply
        assert orch.get_task_state("s3") == TaskState.COMPLETED
        assert provider.generate_reply.call_count == 3

    def test_3b_handle_stream_auto_continues_after_bare_acknowledgment(self, tmp_path):
        provider = MagicMock()
        provider.generate_reply_stream.return_value = iter(["Give me a moment."])
        _bind_structured_responses(
            provider,
            [
                TurnEvaluation(
                    turn_status="NEEDS_CONTINUATION",
                    acknowledgment_text="Give me a moment.",
                )
            ],
        )
        provider.generate_reply.side_effect = [
            ("", [{"name": "calculate", "args": {"expression": "6 * 7"}}]),
            ("6 times 7 is 42.", []),
        ]

        orch = _make_orchestrator(provider, tmp_path=tmp_path)
        chunks = list(orch.handle_stream("Compute 6 * 7", session_id="s3b"))

        combined = " ".join(chunks)
        assert "Give me a moment." in combined
        assert "42" in combined
        assert "calculate" in orch.last_tools_executed
        assert orch.get_task_state("s3b") == TaskState.COMPLETED

    def test_4_multi_step_tool_chain_and_max_iteration_truthfulness(self, tmp_path):
        reg = ToolRegistry()
        executed_order: list[str] = []

        def step_one_handler() -> ToolResult:
            executed_order.append("step_one")
            return ToolResult(success=True, tool_name="step_one", result="step 1 done", verified=True)

        def step_two_handler() -> ToolResult:
            executed_order.append("step_two")
            return ToolResult(success=True, tool_name="step_two", result="step 2 done", verified=True)

        reg.register(
            ToolSchema(name="step_one", description="Step 1", permission_level=PermissionLevel.LOW_RISK, parameters=[]),
            step_one_handler,
        )
        reg.register(
            ToolSchema(name="step_two", description="Step 2", permission_level=PermissionLevel.LOW_RISK, parameters=[]),
            step_two_handler,
        )

        provider = MagicMock()
        provider.generate_reply.side_effect = [
            ("Starting multi-step workflow.", [{"name": "step_one", "args": {}}]),
            ("Running second step.", [{"name": "step_two", "args": {}}]),
            ("Both steps finished successfully.", []),
        ]

        orch = _make_orchestrator(provider, registry=reg, tmp_path=tmp_path)
        acks: list[str] = []
        reply = orch.handle("Run two steps", session_id="s4", on_acknowledgment=acks.append)

        assert executed_order == ["step_one", "step_two"]
        assert acks == ["Starting multi-step workflow.", "Running second step."]
        assert reply == "Both steps finished successfully."
        assert orch.get_task_state("s4") == TaskState.COMPLETED

        # Verify max iterations exhausted does NOT fabricate "Action completed."
        provider_loop = MagicMock()
        provider_loop.generate_reply.return_value = ("Still working.", [{"name": "step_one", "args": {}}])
        orch_loop = _make_orchestrator(provider_loop, registry=reg, tmp_path=tmp_path)
        reply_loop = orch_loop.handle("Infinite loop", session_id="s4b")
        assert "stopped after" in reply_loop.lower()
        assert reply_loop != "Action completed."
        assert orch_loop.get_task_state("s4b") == TaskState.FAILED

    def test_5_clarification_sets_waiting_for_input_and_resumes_on_followup(self, tmp_path):
        provider = MagicMock()
        # Turn 1: AI asks clarifying question -> NEEDS_USER_INPUT
        # Turn 2: User supplies clarification -> task resumes with original request + executes tool
        provider.generate_reply.side_effect = [
            ("Which time zone or city would you like me to check?", []),
            ("", [{"name": "calculate", "args": {"expression": "10 + 5"}}]),
            ("Using your preference, the result is 15.", []),
        ]
        _bind_structured_responses(
            provider,
            [
                TurnEvaluation(
                    turn_status="NEEDS_USER_INPUT",
                    clarification_question="Which time zone or city would you like me to check?",
                )
            ],
        )

        orch = _make_orchestrator(provider, tmp_path=tmp_path)
        q_reply = orch.handle("Check this calculation with my custom offset", session_id="s5")

        assert "Which time zone" in q_reply
        assert orch.get_task_state("s5") == TaskState.WAITING_FOR_INPUT

        final_reply = orch.handle("Use offset +5 for 10", session_id="s5")
        assert "15" in final_reply
        assert orch.get_task_state("s5") == TaskState.COMPLETED
        # Confirm second call received context combining original request + clarification
        resumed_prompt = provider.generate_reply.call_args_list[1].args[0]
        assert "Check this calculation with my custom offset" in resumed_prompt
        assert "Use offset +5 for 10" in resumed_prompt

    def test_6_voice_engine_stays_out_of_listening_while_task_running(self, tmp_path):
        task_mgr = TaskStateManager()
        rec = task_mgr.start_task("default", "Research AI frameworks")
        task_mgr.mark_running(rec.task_id, acknowledgment="Sure, let me look into that.")

        mock_tts = MagicMock(spec=TTSService)
        mock_tts.is_playing = False
        engine = RealTimeVoiceEngine(
            audio_input=MagicMock(spec=AudioInput),
            vad=VoiceActivityDetector(),
            tts_service=mock_tts,
            task_state_manager=task_mgr,
        )

        # Speaking acknowledgment while TaskState == RUNNING must NOT drop back to LISTENING
        engine.speak("Sure, let me look into that.", bg=False)
        assert engine.state == VoiceState.PERFORMING_TASK
        assert engine.task_state == TaskState.RUNNING

        # Once task finishes (COMPLETED), speaking final result returns cleanly to LISTENING
        task_mgr.mark_completed(rec.task_id, result="Done.")
        engine.speak("Here are the top AI agent frameworks.", bg=False)
        assert engine.state == VoiceState.LISTENING
        assert engine.task_state == TaskState.COMPLETED

    def test_7_user_interruption_cancels_active_task_cleanly(self, tmp_path):
        reg = ToolRegistry()
        calls_made: list[str] = []

        def slow_step() -> ToolResult:
            calls_made.append("slow_step")
            return ToolResult(success=True, tool_name="slow_step", result="step done", verified=True)

        reg.register(
            ToolSchema(name="slow_step", description="Step", permission_level=PermissionLevel.LOW_RISK, parameters=[]),
            slow_step,
        )

        provider = MagicMock()
        orch = _make_orchestrator(provider, registry=reg, tmp_path=tmp_path)

        # Simulate user interrupting right after first tool runs (during follow-up generation)
        def interrupt_on_followup(*args, **kwargs):
            if len(calls_made) == 0:
                return ("Working on it.", [{"name": "slow_step", "args": {}}])
            orch.cancel_active_task("s7")
            return ("", [{"name": "slow_step", "args": {}}])

        provider.generate_reply.side_effect = interrupt_on_followup

        reply = orch.handle("Run two slow steps", session_id="s7")
        assert len(calls_made) == 1  # Second step must NOT run after cancellation
        assert "interrupted" in reply.lower()
        assert orch.get_task_state("s7") == TaskState.FAILED

        # Also verify RealTimeVoiceEngine.interrupt_playback cancels active tasks
        task_mgr = orch.task_state_manager
        rec2 = task_mgr.start_task("s7b", "Long task")
        task_mgr.mark_running(rec2.task_id)
        engine = RealTimeVoiceEngine(orchestrator=orch, task_state_manager=task_mgr)
        engine.interrupt_playback()
        assert task_mgr.get_state("s7b") == TaskState.FAILED

    def test_8_tool_failure_and_blackout_reported_truthfully(self, tmp_path):
        reg = ToolRegistry()

        def failing_tool() -> ToolResult:
            return ToolResult(success=False, tool_name="failing_tool", error="Network unreachable", verified=False)

        reg.register(
            ToolSchema(name="failing_tool", description="Fail", permission_level=PermissionLevel.LOW_RISK, parameters=[]),
            failing_tool,
        )

        provider = MagicMock()
        provider.generate_reply.side_effect = [
            ("", [{"name": "failing_tool", "args": {}}]),
            ("", []),  # Empty summary after failure -> must report real error, never "Action completed."
        ]

        orch = _make_orchestrator(provider, registry=reg, tmp_path=tmp_path)
        reply = orch.handle("Run failing check", session_id="s8")

        assert "Network unreachable" in reply
        assert reply != "Action completed."
        assert orch.get_task_state("s8") == TaskState.FAILED

        # Also confirm research_web is blocked in BLACKOUT mode
        sec = get_security_manager()
        sec.set_privacy_mode(PrivacyMode.BLACKOUT)
        exe = ToolExecutor(registry=register_default_tools(ToolRegistry()))
        res_blackout = exe.execute(ToolRequest(tool_name="research_web", arguments={"query": "ai agents"}))
        assert res_blackout.success is False
        assert "blackout" in (res_blackout.error or "").lower()
