"""Comprehensive Phase 2 tests for centralized IntentRouter, CapabilityRegistry, and scoped tool views."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from backend.agent.goal_model import Goal
from backend.agent.planner import Planner
from backend.agent.task_state import TaskState, TaskStateManager
from backend.ai.base import AIProvider
from backend.ai.manager import AIProviderManager
from backend.ai.routing import (
    IntentRouter,
    TOOL_DOMAIN_MAP,
    build_default_profiles,
    get_capability_registry,
    select_tool_declarations,
    select_tool_schemas,
)
from backend.ai.types import (
    AIMode,
    CapabilityCategory,
    CapabilityDescriptor,
    IntentCategory,
    IntentRoute,
    ModelCapability,
    ModelProfileName,
    ProviderMetadata,
    ProviderType,
)
from backend.browser.session_manager import BrowserSessionManager, BrowserTaskStatus
from backend.memory.context.context_manager import ContextManager
from backend.memory.managers.chat_orchestrator import ChatOrchestrator, TurnEvaluation
from backend.memory.short_term.session_manager import SessionManager
from backend.memory.storage.storage import MemoryRepository
from backend.security import PrivacyBlackoutError, PrivacyMode, get_security_manager, reset_security_manager
from backend.tools.permission_manager import PermissionManager
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import PermissionLevel, ToolResult, ToolSchema
from backend.tools.tools import register_default_tools
from backend.voice.audio_queue import AudioPlaybackQueue
from backend.voice.streaming_tts import ElevenLabsStreamingTTS
from backend.voice.voice_engine import RealTimeVoiceEngine


class _FakeDualProvider(AIProvider):
    """Lightweight deterministic provider double for Phase 2 IntentRouter & orchestrator tests."""

    def __init__(
        self,
        *,
        provider_type: ProviderType,
        provider_name: str,
        model_name: str,
        supports_vision: bool = False,
    ) -> None:
        self._provider_type = provider_type
        self._provider_name = provider_name
        self._model_name = model_name
        self._supports_vision = supports_vision
        self.reply_calls: list[dict[str, Any]] = []
        self.structured_calls: list[dict[str, Any]] = []
        self.reply_sequence: list[Any] = []
        self.structured_sequence: list[str] = []

    @property
    def provider_type(self) -> ProviderType:
        return self._provider_type

    @property
    def provider_name(self) -> str:
        return self._provider_name

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def supports_vision(self) -> bool:
        return self._supports_vision

    def is_available(self) -> bool:
        return True

    def generate_reply(
        self,
        message: str,
        history: list[dict[str, str]] | None = None,
        memory_brief: str | None = None,
        tools: list[dict[str, Any]] | None = None,
        *,
        model_override: str | None = None,
        temperature: float | None = None,
        max_output_tokens: int | None = None,
        timeout_sec: float | None = None,
    ) -> tuple[str | None, list[dict[str, Any]]]:
        self.reply_calls.append(
            {
                "message": message,
                "tools": tools or [],
                "tool_names": {t["name"] for t in (tools or [])},
                "model": model_override or self._model_name,
            }
        )
        if self.reply_sequence:
            nxt = self.reply_sequence.pop(0)
            return nxt if isinstance(nxt, tuple) else (nxt, [])
        return f"{self._provider_name}:{model_override or self._model_name}", []

    def generate_reply_stream(self, message: str, history=None, memory_brief=None, **kwargs):
        yield f"stream:{self._provider_name}"

    def generate_structured(self, prompt: str, response_schema: Any, **kwargs) -> str:
        self.structured_calls.append({"schema": response_schema.__name__, "prompt": prompt})
        if self.structured_sequence:
            return self.structured_sequence.pop(0)
        if response_schema.__name__ == "TurnEvaluation":
            return TurnEvaluation(turn_status="FINAL_ANSWER").model_dump_json()
        if response_schema.__name__ == "_DisambiguationPayload":
            return '{"intent": "computer_action", "needs_tools": true, "needs_clarification": false, "reason": "AI disambiguated action"}'
        return '{"should_save": false, "source": "ai"}'

    def analyze_image(self, image_bytes: bytes, prompt: str, *, mime_type: str = "image/jpeg", **kwargs) -> str:
        if not self._supports_vision:
            raise NotImplementedError("Text-only model")
        return '{"description": "screen ok", "elements": []}'


def _make_orchestrator(
    provider: AIProvider,
    tmp_dir: str,
    *,
    registry: ToolRegistry | None = None,
) -> ChatOrchestrator:
    db_path = Path(tmp_dir) / "phase2_routing.db"
    repo = MemoryRepository(db_path=db_path)
    ctx_mgr = MagicMock(spec=ContextManager)
    ctx_mgr.retrieve_context.return_value = {"memories": []}
    ctx_mgr.retrieve_rag_context.return_value = ""
    ctx_mgr.retrieve_graph_context.return_value = ""
    reg = registry or register_default_tools(ToolRegistry())
    exe = ToolExecutor(registry=reg, permission_manager=PermissionManager())
    return ChatOrchestrator(
        ai_provider=provider,
        memory_repository=repo,
        context_manager=ctx_mgr,
        tool_registry=reg,
        tool_executor=exe,
        task_state_manager=TaskStateManager(),
        session_manager=SessionManager(),
    )


@pytest.fixture(autouse=True)
def _clean_sec():
    reset_security_manager()
    yield
    reset_security_manager()


def test_01_simple_conversational_classification():
    reg = register_default_tools(ToolRegistry())
    route = IntentRouter.route("Hello!", registry=reg)
    assert isinstance(route, IntentRoute)
    assert route.request_id
    assert route.primary_intent == IntentCategory.CONVERSATION
    assert route.required_capabilities == [CapabilityCategory.CONVERSATION]
    assert route.selected_profile == ModelProfileName.FAST_CHAT
    assert route.tools_required is False
    assert route.requires_reasoning is False
    assert route.requires_execution is False
    assert route.needs_clarification is False
    assert route.selected_tool_names == ()


def test_02_simple_factual_question_no_unnecessary_tools():
    reg = register_default_tools(ToolRegistry())
    for q in ("What is artificial intelligence?", "What is Python?"):
        route = IntentRouter.route(q, registry=reg)
        assert route.primary_intent == IntentCategory.INFORMATION_RETRIEVAL
        assert CapabilityCategory.CONVERSATION in route.required_capabilities
        assert CapabilityCategory.KNOWLEDGE_RETRIEVAL in route.required_capabilities
        assert route.selected_profile == ModelProfileName.FAST_CHAT
        assert route.tools_required is False
        assert route.requires_execution is False
        assert route.selected_tool_names == ()


def test_03_coding_question_classification():
    reg = register_default_tools(ToolRegistry())
    route = IntentRouter.route("Explain this Python error", registry=reg)
    assert route.primary_intent == IntentCategory.CODING
    assert CapabilityCategory.CONVERSATION in route.required_capabilities
    assert CapabilityCategory.CODING in route.required_capabilities
    assert route.selected_profile == ModelProfileName.CODING
    assert route.requires_reasoning is True
    assert route.requires_execution is False
    assert route.tools_required is False
    assert route.selected_tool_names == ()


def test_04_coding_implementation_and_debugging_classification():
    reg = register_default_tools(ToolRegistry())
    route = IntentRouter.route("Fix this bug in my project", registry=reg)
    assert route.primary_intent == IntentCategory.CODING
    assert CapabilityCategory.REASONING in route.required_capabilities
    assert CapabilityCategory.CODING in route.required_capabilities
    assert CapabilityCategory.COMPUTER_ACTION in route.required_capabilities
    assert route.selected_profile == ModelProfileName.CODING
    assert route.requires_reasoning is True
    assert route.requires_execution is True
    assert route.tools_required is True
    assert "coding" in route.relevant_tool_domains
    assert set(route.selected_tool_names).issubset(TOOL_DOMAIN_MAP["coding"])
    assert "open_website" not in route.selected_tool_names
    assert "send_email" not in route.selected_tool_names


def test_05_browser_navigation_classification():
    reg = register_default_tools(ToolRegistry())
    route = IntentRouter.route("Search Amazon for wireless headphones", registry=reg)
    assert route.primary_intent == IntentCategory.BROWSER_AUTOMATION
    assert route.required_capabilities == [CapabilityCategory.BROWSER]
    assert route.selected_profile == ModelProfileName.GENERAL
    assert route.requires_execution is True
    assert route.tools_required is True
    assert route.relevant_tool_domains == ("browser",)
    assert "search_amazon" in route.selected_tool_names
    assert "delete_file" not in route.selected_tool_names


def test_06_computer_action_classification():
    reg = register_default_tools(ToolRegistry())
    route = IntentRouter.route("Open Notepad and type text Hello", registry=reg)
    assert route.primary_intent == IntentCategory.COMPUTER_ACTION
    assert CapabilityCategory.COMPUTER_ACTION in route.required_capabilities
    assert route.selected_profile == ModelProfileName.GENERAL
    assert route.requires_execution is True
    assert route.tools_required is True
    assert "open_application" in route.selected_tool_names
    assert "search_amazon" not in route.selected_tool_names
    assert "create_word_document" not in route.selected_tool_names


def test_07_vision_classification():
    reg = register_default_tools(ToolRegistry())
    route = IntentRouter.route("Read this image and explain it", registry=reg)
    assert route.primary_intent == IntentCategory.VISION
    assert CapabilityCategory.VISION in route.required_capabilities
    assert CapabilityCategory.CONVERSATION in route.required_capabilities
    assert route.selected_profile == ModelProfileName.VISION
    assert route.requires_execution is False
    assert route.tools_required is False
    assert route.selected_tool_names == ()

    cam_route = IntentRouter.route("Capture a camera frame and analyze what you see", registry=reg)
    assert cam_route.primary_intent == IntentCategory.VISION
    assert cam_route.requires_execution is True
    assert set(cam_route.selected_tool_names).issubset(TOOL_DOMAIN_MAP["vision"])


def test_08_document_processing_classification():
    reg = register_default_tools(ToolRegistry())
    route = IntentRouter.route("Create a Word document about renewable energy", registry=reg)
    assert route.primary_intent == IntentCategory.DOCUMENT_PROCESSING
    assert CapabilityCategory.DOCUMENT in route.required_capabilities
    assert route.selected_profile == ModelProfileName.GENERAL
    assert route.requires_execution is True
    assert route.relevant_tool_domains == ("document",)
    assert "create_word_document" in route.selected_tool_names
    assert "browser_open" not in route.selected_tool_names


def test_09_research_classification():
    reg = register_default_tools(ToolRegistry())
    route = IntentRouter.route("Compare three laptops and recommend one", registry=reg)
    assert CapabilityCategory.RESEARCH in route.required_capabilities
    assert CapabilityCategory.REASONING in route.required_capabilities
    assert route.selected_profile == ModelProfileName.REASONING
    assert route.requires_reasoning is True
    assert route.requires_execution is True
    assert "research_web" in route.selected_tool_names


def test_10_multi_intent_classification():
    reg = register_default_tools(ToolRegistry())

    r1 = IntentRouter.route(
        "Search for the best laptop under ₹60,000, compare the specifications, and open the best option.",
        registry=reg,
    )
    assert CapabilityCategory.RESEARCH in r1.required_capabilities
    assert CapabilityCategory.REASONING in r1.required_capabilities
    assert CapabilityCategory.BROWSER in r1.required_capabilities
    assert CapabilityCategory.MULTI_STEP_WORKFLOW in r1.required_capabilities
    assert r1.selected_profile == ModelProfileName.REASONING
    assert r1.requires_reasoning is True
    assert r1.requires_execution is True
    assert r1.is_multi_step is True
    assert "research_web" in r1.selected_tool_names
    assert "open_website" in r1.selected_tool_names or "browser_open" in r1.selected_tool_names

    r2 = IntentRouter.route("Find a restaurant and book a table", registry=reg)
    assert CapabilityCategory.RESEARCH in r2.required_capabilities
    assert CapabilityCategory.REASONING in r2.required_capabilities
    assert CapabilityCategory.BROWSER in r2.required_capabilities

    r3 = IntentRouter.route("Download this PDF and summarize it", registry=reg)
    assert CapabilityCategory.BROWSER in r3.required_capabilities
    assert CapabilityCategory.DOCUMENT in r3.required_capabilities
    assert CapabilityCategory.REASONING in r3.required_capabilities
    assert r3.is_multi_step is True


def test_11_ambiguous_requests_require_clarification_without_inventing_actions():
    reg = register_default_tools(ToolRegistry())

    food = IntentRouter.route("Order food.", registry=reg)
    assert food.primary_intent == IntentCategory.CLARIFICATION_NEEDED
    assert food.needs_clarification is True
    assert len(food.missing_preferences) >= 1
    assert food.tools_required is False
    assert food.requires_execution is False
    assert food.selected_tool_names == ()
    assert select_tool_declarations(reg, food) == []

    booking = IntentRouter.route("Book a restaurant.", registry=reg)
    assert booking.primary_intent == IntentCategory.CLARIFICATION_NEEDED
    assert booking.needs_clarification is True
    assert "date and time" in booking.missing_preferences
    assert booking.selected_tool_names == ()


def test_12_missing_preferences_not_repeatedly_asked_when_in_context():
    reg = register_default_tools(ToolRegistry())
    food_ctx = IntentRouter.route(
        "Order food",
        history=[{"role": "user", "content": "I really want chicken biryani from Paradise tonight"}],
        registry=reg,
    )
    assert food_ctx.needs_clarification is False
    assert food_ctx.tools_required is True
    assert CapabilityCategory.BROWSER in food_ctx.required_capabilities

    booking_ctx = IntentRouter.route(
        "Book a restaurant",
        context_brief="User preference: Italian restaurant for 4 people at 8pm tonight",
        registry=reg,
    )
    assert booking_ctx.needs_clarification is False
    assert booking_ctx.tools_required is True


def test_13_conversation_followup_vs_unrelated_background_session():
    reg = register_default_tools(ToolRegistry())
    followup = IntentRouter.route(
        "Select the second one",
        has_browser_activity=True,
        active_task_domains=("browser",),
        registry=reg,
    )
    assert followup.tools_required is True
    assert "browser" in followup.relevant_tool_domains

    unrelated = IntentRouter.route(
        "What is 2 + 2?",
        has_browser_activity=True,
        active_task_domains=("browser",),
        registry=reg,
    )
    assert unrelated.primary_intent == IntentCategory.INFORMATION_RETRIEVAL
    assert unrelated.selected_profile == ModelProfileName.FAST_CHAT
    assert unrelated.tools_required is False
    assert unrelated.selected_tool_names == ()


def test_14_active_task_continuation_updates_original_task_without_duplicates():
    local = _FakeDualProvider(provider_type=ProviderType.LOCAL, provider_name="ollama", model_name="llama3.2:latest")
    cloud = _FakeDualProvider(provider_type=ProviderType.CLOUD, provider_name="gemini", model_name="gemini-3.5-flash-lite", supports_vision=True)
    mgr = AIProviderManager(local_provider=local, cloud_provider=cloud, mode=AIMode.AUTO, profiles=build_default_profiles())

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
        orch = _make_orchestrator(mgr, tmp_dir)
        # Turn 1: Ambiguous "Order food." asks clarification and waits on task_rec
        reply1 = orch.handle("Order food.", session_id="s_clar")
        assert "what food" in reply1.lower() or "cuisine" in reply1.lower()
        assert len(cloud.reply_calls) == 0
        assert len(local.reply_calls) == 0
        task1 = orch.task_state_manager.get_session_task("s_clar")
        assert task1 is not None
        assert task1.state == TaskState.WAITING_FOR_INPUT

        # Turn 2: User supplies missing preference -> resumes SAME task_id!
        cloud.reply_sequence = [("Searching Paradise for chicken biryani.", [])]
        reply2 = orch.handle("Chicken biryani from Paradise", session_id="s_clar")
        assert "biryani" in reply2.lower()
        task2 = orch.task_state_manager.get_session_task("s_clar")
        assert task2 is not None
        assert task2.task_id == task1.task_id
        assert task2.state == TaskState.COMPLETED


def test_15_completed_task_is_not_accidentally_resumed():
    local = _FakeDualProvider(provider_type=ProviderType.LOCAL, provider_name="ollama", model_name="llama3.2:latest")
    cloud = _FakeDualProvider(provider_type=ProviderType.CLOUD, provider_name="gemini", model_name="gemini-3.5-flash-lite", supports_vision=True)
    mgr = AIProviderManager(local_provider=local, cloud_provider=cloud, mode=AIMode.AUTO, profiles=build_default_profiles())

    # Simulate a COMPLETED browser session in BrowserSessionManager
    br_mgr = BrowserSessionManager()
    st = br_mgr.ensure_goal("Search Amazon for kettle", session_id="s_done", owner_id="local")
    br_mgr.mark_completed("Done kettle", session_id="s_done", owner_id="local")
    assert st.task_id

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
        orch = _make_orchestrator(mgr, tmp_dir)
        # Turn 1 completes
        r1 = orch.handle("What is the capital of Japan?", session_id="s_done")
        t1 = orch.task_state_manager.get_session_task("s_done")
        assert t1 is not None and t1.state == TaskState.COMPLETED
        assert "ollama" in r1

        # Turn 2 starts fresh task and stays in CONVERSATION without resuming completed task
        r2 = orch.handle("Thanks!", session_id="s_done")
        t2 = orch.task_state_manager.get_session_task("s_done")
        assert t2 is not None
        assert t2.task_id != t1.task_id
        assert orch.get_last_intent_route("s_done").primary_intent == IntentCategory.CONVERSATION
        assert "ollama" in r2


def test_16_scoped_tool_declarations_and_planner_scoping():
    reg = register_default_tools(ToolRegistry())
    total_tools = len(reg.list_schemas())
    assert total_tools >= 50

    doc_route = IntentRouter.route("Create a PowerPoint presentation with 3 slides", registry=reg)
    doc_decls = select_tool_declarations(reg, doc_route, schema_format="gemini")
    assert 0 < len(doc_decls) < total_tools
    doc_names = {d["name"] for d in doc_decls}
    assert "create_powerpoint_presentation" in doc_names
    assert "delete_file" not in doc_names
    assert "browser_open" not in doc_names

    # Verify Planner prompts use scoped tools rather than dumping all ~85 tools for focused goals
    cloud = _FakeDualProvider(provider_type=ProviderType.CLOUD, provider_name="gemini", model_name="gemini-flash-latest", supports_vision=True)
    planner = Planner(ai_provider=cloud, tool_registry=reg)
    cloud.structured_sequence = ['{"steps": [{"tool_name": "open_application", "description": "Open Notepad", "arguments_json": "{\\"application\\": \\"notepad\\"}", "dependencies": []}]}']
    plan = planner.create_plan(Goal(description="Open Notepad"))
    assert len(plan.steps) == 1
    planning_prompt = cloud.structured_calls[0]["prompt"]
    assert "- open_application(" in planning_prompt
    assert "- train_start_tracking(" not in planning_prompt


def test_17_custom_dynamically_registered_tools_preserved():
    reg = register_default_tools(ToolRegistry())
    reg.register(
        ToolSchema(
            name="custom_diag_probe",
            description="Run custom workspace probe",
            parameters=[],
            permission_level=PermissionLevel.READ_ONLY,
        ),
        handler=lambda: ToolResult(success=True, tool_name="custom_diag_probe", output="ok"),
    )

    conv = IntentRouter.route("Good evening!", registry=reg)
    assert select_tool_declarations(reg, conv) == []

    action = IntentRouter.route("Open Notepad", registry=reg)
    names = {d["name"] for d in select_tool_declarations(reg, action)}
    assert "open_application" in names
    assert "custom_diag_probe" in names


def test_18_tool_access_restrictions_and_security_filters():
    reg = register_default_tools(ToolRegistry())
    coding_route = IntentRouter.route("Fix this bug in my project", registry=reg)

    # Whitelist + explicit exclude respected cleanly
    scoped = select_tool_schemas(
        reg,
        coding_route,
        allowed_tool_names={"read_file", "list_files", "execute_terminal_command"},
        exclude_tools={"execute_terminal_command"},
    )
    assert {s.name for s in scoped} == {"read_file", "list_files"}

    # Intent classification alone never bypasses Confirmation Gate in ToolExecutor
    local = _FakeDualProvider(provider_type=ProviderType.LOCAL, provider_name="ollama", model_name="llama3.2:latest")
    cloud = _FakeDualProvider(provider_type=ProviderType.CLOUD, provider_name="gemini", model_name="gemini-3.5-flash-lite", supports_vision=True)
    mgr = AIProviderManager(local_provider=local, cloud_provider=cloud, mode=AIMode.AUTO, profiles=build_default_profiles())
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
        orch = _make_orchestrator(mgr, tmp_dir, registry=reg)
        cloud.reply_sequence = [
            (None, [{"name": "delete_file", "args": {"path": "important.txt"}}]),
        ]
        reply = orch.handle("Delete file important.txt in my workspace", session_id="s_perm")
        assert "confirm" in reply.lower() or "confirmation" in reply.lower()


def test_19_blackout_compatibility():
    reg = register_default_tools(ToolRegistry())
    sec = get_security_manager()
    sec.set_privacy_mode(PrivacyMode.BLACKOUT)

    route = IntentRouter.route(
        "Research this topic on websites and open Amazon",
        security_blackout=True,
        registry=reg,
    )
    assert "browser" not in route.relevant_tool_domains
    assert "research" not in route.relevant_tool_domains
    assert not any(name.startswith("browser_") for name in route.selected_tool_names)

    local = _FakeDualProvider(provider_type=ProviderType.LOCAL, provider_name="ollama", model_name="llama3.2:latest")
    cloud = _FakeDualProvider(provider_type=ProviderType.CLOUD, provider_name="gemini", model_name="gemini-3.5-flash-lite", supports_vision=True)
    mgr = AIProviderManager(local_provider=local, cloud_provider=cloud, mode=AIMode.AUTO, profiles=build_default_profiles())

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
        orch = _make_orchestrator(mgr, tmp_dir, registry=reg)
        with pytest.raises(PrivacyBlackoutError):
            orch.handle("Hello")


def test_20_local_cloud_auto_model_profile_and_routing_decision_integration():
    local = _FakeDualProvider(provider_type=ProviderType.LOCAL, provider_name="ollama", model_name="llama3.2:latest")
    cloud = _FakeDualProvider(provider_type=ProviderType.CLOUD, provider_name="gemini", model_name="gemini-3.5-flash-lite", supports_vision=True)

    mgr = AIProviderManager(local_provider=local, cloud_provider=cloud, mode=AIMode.AUTO, profiles=build_default_profiles())
    mgr.generate_reply("Compare three laptops and recommend one")
    dec = mgr.last_routing_decision
    assert dec is not None
    assert dec.profile == ModelProfileName.REASONING
    assert "research" in dec.required_capabilities
    assert "reasoning" in dec.required_capabilities
    assert dec.selected_provider_name == "gemini"

    # LOCAL mode honors local selection while preserving IntentRouter telemetry
    mgr.mode = AIMode.LOCAL
    mgr.generate_reply("Hello!")
    assert mgr.last_routing_decision.selected_provider_name == "ollama"
    assert mgr.last_routing_decision.intent == "conversation"

    # CLOUD mode honors cloud selection
    mgr.mode = AIMode.CLOUD
    mgr.generate_reply("What is artificial intelligence?")
    assert mgr.last_routing_decision.selected_provider_name == "gemini"
    assert mgr.last_routing_decision.intent == "information_retrieval"


def test_21_capability_registry_extensibility_and_low_confidence_disambiguation():
    cap_reg = get_capability_registry()
    all_caps = {d.category for d in cap_reg.list_capabilities()}
    assert len(all_caps) == 10
    assert cap_reg.domains_for([CapabilityCategory.BROWSER, CapabilityCategory.DOCUMENT]) == ("browser", "document")

    # Optional low-confidence AI disambiguation only activates when confidence < 0.55 and opt-in
    local = _FakeDualProvider(provider_type=ProviderType.LOCAL, provider_name="ollama", model_name="llama3.2:latest")
    cloud = _FakeDualProvider(provider_type=ProviderType.CLOUD, provider_name="gemini", model_name="gemini-3.5-flash-lite")
    mgr = AIProviderManager(local_provider=local, cloud_provider=cloud, mode=AIMode.AUTO, profiles=build_default_profiles())

    high_conf = IntentRouter.route("Hello!")
    unchanged = IntentRouter.disambiguate_with_provider(high_conf, text="Hello!", provider=mgr)
    assert unchanged.disambiguated_by_ai is False
    assert len(local.structured_calls) == 0

    low_conf = IntentRouter.route(
        "Please make and execute all the necessary changes across those items we discussed earlier whenever you are ready to proceed"
    )
    assert low_conf.confidence < 0.55
    refined = IntentRouter.disambiguate_with_provider(low_conf, text="organize items", provider=mgr)
    assert refined.disambiguated_by_ai is True
    assert refined.primary_intent == IntentCategory.COMPUTER_ACTION


def test_22_voice_and_streaming_workflow_regression():
    local = _FakeDualProvider(provider_type=ProviderType.LOCAL, provider_name="ollama", model_name="llama3.2:latest")
    cloud = _FakeDualProvider(provider_type=ProviderType.CLOUD, provider_name="gemini", model_name="gemini-3.5-flash-lite", supports_vision=True)
    mgr = AIProviderManager(local_provider=local, cloud_provider=cloud, mode=AIMode.AUTO, profiles=build_default_profiles())

    received: list[bytes] = []
    mock_tts = MagicMock(spec=ElevenLabsStreamingTTS)
    mock_tts.stream_text.return_value = iter([b"pcm_chunk"])

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
        orch = _make_orchestrator(mgr, tmp_dir)
        engine = RealTimeVoiceEngine(
            orchestrator=orch,
            streaming_tts=mock_tts,
            audio_queue=AudioPlaybackQueue(output_sink=lambda b: received.append(b)),
        )
        res = engine.process_turn("Hi Hey Luck!")
        assert res["status"] == "success"
        assert "ollama" in res["response_text"]
        assert orch.get_last_intent_route().primary_intent == IntentCategory.CONVERSATION

        stream_clar = list(orch.handle_stream("Order food.", session_id="s_stream"))
        assert len(stream_clar) == 1
        assert orch.get_task_state("s_stream") == TaskState.WAITING_FOR_INPUT
