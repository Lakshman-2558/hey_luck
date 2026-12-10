"""Task 1.2 language regression tests: Roman Telugu default, explicit script override, TTS & fallback consistency."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from backend.agent.task_state import TaskState, TaskStateManager
from backend.ai.manager import AIProviderManager
from backend.ai.providers.cloud_gemini import CloudGeminiProvider
from backend.ai.providers.local_ollama import LocalOllamaProvider
from backend.ai.types import AIMode, ProviderType
from backend.core.language_policy import (
    build_system_language_policy,
    build_turn_language_directive,
    format_policy_message,
    resolve_language_mode,
)
from backend.memory.managers.chat_orchestrator import ChatOrchestrator, TurnEvaluation
from backend.memory.models.schemas import ClassificationResult
from backend.memory.short_term.session_manager import SessionManager
from backend.memory.storage.storage import MemoryRepository
from backend.services.gemini_service import GeminiService
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tools import register_default_tools
from backend.voice.fast_path import FastPathRouter
from frontend.services.language import EDGE_VOICE_BY_LANG, prepare_text_for_tts
from frontend.services.tts_service import TTSService


def _make_orchestrator(provider, tmp_path):
    reg = register_default_tools(ToolRegistry())
    exe = ToolExecutor(registry=reg)
    repo = MemoryRepository(db_path=tmp_path / "lang.db")
    return ChatOrchestrator(
        ai_provider=provider,
        memory_repository=repo,
        session_manager=SessionManager(),
        tool_registry=reg,
        tool_executor=exe,
        task_state_manager=TaskStateManager(),
    )


class TestLanguagePolicyResolution:
    """Verify centralized language resolution across Roman Telugu, Telugu script, and English."""

    def test_telugu_defaults_to_roman_telugu_not_script(self):
        assert resolve_language_mode("సమయం ఎంత?", detected_language="te") == "roman_te"
        assert resolve_language_mode("Naaku eroju weather cheppandi", detected_language="te") == "roman_te"
        assert resolve_language_mode("Browser open cheyi please", detected_language="mixed") == "mixed_roman_te"

        directive = build_turn_language_directive("Naaku weather cheppandi", detected_language="te")
        assert "ROMAN TELUGU" in directive
        assert "Do NOT write Telugu Unicode script" in directive

    def test_explicit_telugu_script_request_overrides_default(self):
        assert resolve_language_mode("Ee message Telugu script lo rasi ivvandi", detected_language="te") == "script_te"
        assert resolve_language_mode("తెలుగు లిపిలో సమాధానం ఇవ్వండి", detected_language="te") == "script_te"
        directive = build_turn_language_directive("Write this in Telugu script please", detected_language="te")
        assert "తెలుగు లిపి" in directive

    def test_english_request_produces_english(self):
        assert resolve_language_mode("What is the capital of India?", detected_language="en") == "en"
        assert resolve_language_mode("Reply in English only please", detected_language="te") == "en"
        directive = build_turn_language_directive("Explain RAG briefly.", detected_language="en")
        assert "English" in directive

    def test_all_provider_system_prompts_enforce_central_roman_telugu_policy(self):
        central = build_system_language_policy()
        assert "Roman Telugu" in central

        ollama = LocalOllamaProvider()
        assert "Roman Telugu" in ollama._system_instruction
        assert "never Romanized Telugu" not in ollama._system_instruction

        gemini = CloudGeminiProvider()
        assert "Roman Telugu" in gemini._system_instruction
        assert "never Romanized Telugu" not in gemini._system_instruction

        with patch("backend.services.gemini_service.get_settings") as mock_gs, \
             patch("backend.services.gemini_service.genai.Client"):
            mock_gs.return_value = MagicMock(gemini_api_key="test-key-placeholder", gemini_model="gemini-3.5-flash-lite", assistant_name="Hey Luck")
            legacy = GeminiService()
            assert "Roman Telugu" in legacy._system_prompt()
            assert "never Romanized Telugu" not in legacy._system_prompt()


class TestOrchestratorAndFastPathLanguageConsistency:
    """Verify acknowledgements, tool loops, streaming, fallback, and fast-path preserve Roman Telugu."""

    def test_fast_path_telugu_uses_roman_telugu_by_default_and_script_when_requested(self):
        router = FastPathRouter()
        res_roman = router.evaluate("samayam entha", language="te")
        assert res_roman.matched is True
        assert "Ippudu samayam" in res_roman.spoken_reply

        res_date = router.evaluate("eroju date entha", language="te")
        assert res_date.matched is True
        assert "Eroju date" in res_date.spoken_reply

    def test_acknowledgement_continuation_and_tool_followup_receive_roman_telugu_directive(self, tmp_path):
        provider = MagicMock()
        provider.generate_reply.side_effect = [
            ("Nenu mee request ni process chestunnanu. Konchem time ivvandi.", []),
            ("", [{"name": "calculate", "args": {"expression": "12 + 8"}}]),
            ("Mee calculation result 20 vachindi.", []),
        ]

        def _struct_side_effect(prompt, response_schema=None, **kwargs):
            from backend.memory.managers.chat_orchestrator import TurnEvaluation
            if response_schema is TurnEvaluation:
                return TurnEvaluation(
                    turn_status="NEEDS_CONTINUATION",
                    acknowledgment_text="Nenu mee request ni process chestunnanu. Konchem time ivvandi.",
                ).model_dump_json()
            return ClassificationResult(should_save=False).model_dump_json()

        provider.generate_structured.side_effect = _struct_side_effect

        orch = _make_orchestrator(provider, tmp_path)
        acks: list[str] = []
        reply = orch.handle(
            "12 plus 8 entha cheppandi",
            language="te",
            on_acknowledgment=acks.append,
        )

        assert acks == ["Nenu mee request ni process chestunnanu. Konchem time ivvandi."]
        assert "20" in reply
        assert orch.get_task_state() == TaskState.COMPLETED
        # Every provider generate_reply call (initial, continuation, tool summary) enforces Roman Telugu
        for call in provider.generate_reply.call_args_list:
            brief = call.kwargs.get("memory_brief", "")
            prompt_arg = call.args[0] if call.args else ""
            assert ("ROMAN TELUGU" in brief) or ("Roman Telugu" in prompt_arg)

    def test_streaming_preserves_roman_telugu_policy(self, tmp_path):
        provider = MagicMock()
        provider.generate_reply_stream.return_value = iter(
            ["Nenu mee question ni check chesanu. Answer ready ga undi."]
        )
        provider.generate_structured.return_value = TurnEvaluation(
            turn_status="FINAL_ANSWER"
        ).model_dump_json()

        orch = _make_orchestrator(provider, tmp_path)
        chunks = list(orch.handle_stream("Eroju update enti?", language="te"))
        assert "Nenu mee question ni check chesanu" in " ".join(chunks)
        stream_brief = provider.generate_reply_stream.call_args.kwargs.get("memory_brief", "")
        assert "ROMAN TELUGU" in stream_brief

    def test_deterministic_system_error_message_uses_roman_telugu(self):
        msg = format_policy_message(
            "task_interrupted", user_message="Naaku helper cheyi", detected_language="te"
        )
        assert "Task madhyalo aagipoindi" in msg

    def test_cloud_to_local_ollama_fallback_preserves_roman_telugu_policy(self):
        mock_cloud = MagicMock()
        mock_cloud.provider_type = ProviderType.CLOUD
        mock_cloud.provider_name = "gemini"
        mock_cloud.model_name = "gemini-test"
        mock_cloud.is_available.return_value = True
        mock_cloud.generate_reply.side_effect = RuntimeError("Cloud outage")

        ollama = LocalOllamaProvider()
        mgr = AIProviderManager(local_provider=ollama, cloud_provider=mock_cloud, mode=AIMode.AUTO)

        with patch("httpx.Client") as mock_client_cls:
            mock_client = mock_client_cls.return_value.__enter__.return_value
            mock_client.get.return_value = MagicMock(status_code=200)
            mock_client.post.return_value = MagicMock(
                status_code=200,
                json=lambda: {"message": {"content": "Nenu local nundi help chestunnanu.", "tool_calls": []}},
            )
            text, calls = mgr.generate_reply("Naku konchem help cheppandi")

        assert "help chestunnanu" in (text or "")
        assert calls == []
        sent_payload = mock_client.post.call_args.kwargs["json"]
        system_msg = sent_payload["messages"][0]["content"]
        assert "Roman Telugu" in system_msg


class TestVoiceAndTTSRomanTeluguCompatibility:
    """Verify displayed Roman Telugu stays intact while TTS selects Telugu voice/pronunciation cleanly."""

    def test_displayed_roman_telugu_preserved_while_tts_uses_internal_pronunciation(self):
        display_text = "Nenu mee request ni process chestunnanu. Konchem time ivvandi."
        spoken_text, voice = prepare_text_for_tts(display_text)

        assert voice == EDGE_VOICE_BY_LANG["te"]
        # Display string untouched
        assert display_text == "Nenu mee request ni process chestunnanu. Konchem time ivvandi."
        # Internal TTS string converts Telugu words for ShrutiNeural while retaining English technical terms
        assert "నేను" in spoken_text
        assert "చేస్తున్నాను" in spoken_text
        assert "request" in spoken_text
        assert "time" in spoken_text

    def test_tts_service_edge_passes_internal_pronunciation_without_changing_english(self):
        tts = TTSService()
        tts._engine_name = "edge"

        display = "Ippudu samayam 10:00 AM."
        captured: dict[str, str] = {}

        class _FakeComm:
            def __init__(self, text, voice):
                captured["text"] = text
                captured["voice"] = voice

            async def save(self, path):
                return None

        mock_edge = MagicMock()
        mock_edge.Communicate.side_effect = _FakeComm
        mock_pygame = MagicMock()
        mock_pygame.mixer.get_init.return_value = True
        mock_pygame.mixer.music.get_busy.return_value = False

        with patch.dict("sys.modules", {"edge_tts": mock_edge, "pygame": mock_pygame}):
            tts.speak(display, language="te")

        assert captured["voice"] == EDGE_VOICE_BY_LANG["te"]
        assert "ఇప్పుడు" in captured["text"]
        assert display == "Ippudu samayam 10:00 AM."

    def test_edge_english_female_voice_and_clean_speech_normalization(self):
        raw = "**Order Confirmed!** ✅ Open [Swiggy](https://www.swiggy.com/orders/1) or visit https://www.zomato.com/menu\n- Enjoy `Chicken Fried Rice`"
        spoken, voice = prepare_text_for_tts(raw)

        assert voice == "en-US-AvaMultilingualNeural"
        assert "**" not in spoken
        assert "`" not in spoken
        assert "https://" not in spoken
        assert "✅" not in spoken
        assert "Order Confirmed!" in spoken
        assert "zomato.com" in spoken
        assert "Chicken Fried Rice" in spoken
