"""Turn orchestrator: profile memory + structured classifier + ConflictResolver + ContextManager + Gemini.

Manages the complete pipeline flow of a user message:
1. Classifies the message (save/ignore/update decision via MemoryClassifier).
2. Resolves entity identity & update intent via MemoryConflictResolver (Rules 1-6).
3. Records short-term RAM turns via SessionManager.
4. Retrieves relevant long-term context via ContextManager.
5. Generates the final Gemini response via GeminiService.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from backend.core.logging import get_logger
from backend.memory.context.context_manager import ContextManager
from backend.memory.extraction.classifier import MemoryClassifier
from backend.memory.long_term.profile_repository import ProfileRepository
from backend.memory.models.schemas import (
    ClassificationResult,
    MemoryCategory,
)
from backend.memory.ranking.conflict_resolver import MemoryConflictResolver
from backend.memory.short_term.session_manager import SessionManager
from backend.memory.storage.storage import MemoryRepository
from backend.services.gemini_service import GeminiService, GeminiServiceError
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tools import register_default_tools

logger = get_logger(__name__)


class ChatOrchestrator:
    """Handles turn pipeline with ConflictResolver, SessionManager, ContextManager, Gemini, and ToolEngine."""

    def __init__(
        self,
        gemini_service: GeminiService | None = None,
        memory_repository: MemoryRepository | None = None,
        context_manager: ContextManager | None = None,
        session_manager: SessionManager | None = None,
        conflict_resolver: MemoryConflictResolver | None = None,
        tool_registry: ToolRegistry | None = None,
        tool_executor: ToolExecutor | None = None,
        agent_orchestrator: Any | None = None,
    ) -> None:
        self._memories = memory_repository or MemoryRepository()
        self._profiles = ProfileRepository(db_path=getattr(self._memories, "_db_path", None))
        self._classifier = MemoryClassifier(gemini_service=gemini_service)
        self._context_mgr = context_manager or ContextManager(repository=self._memories)
        self._session_mgr = session_manager or SessionManager()
        self._conflict_resolver = conflict_resolver or MemoryConflictResolver()
        self._gemini = gemini_service or GeminiService()

        # Tool Engine & Agent Engine integration
        self._tool_registry = tool_registry or register_default_tools(ToolRegistry())
        self._tool_executor = tool_executor or ToolExecutor(registry=self._tool_registry)
        from backend.agent.agent_orchestrator import AgentOrchestrator
        self._agent_orchestrator = agent_orchestrator or AgentOrchestrator(
            gemini_service=self._gemini,
            executor=None,
        )
        self._last_tools_executed: list[str] = []

    @property
    def last_tools_executed(self) -> list[str]:
        """Return tools executed in the most recent turn."""
        return list(self._last_tools_executed)

    @property
    def session_manager(self) -> SessionManager:
        """Return the orchestrator's SessionManager instance."""
        return self._session_mgr

    @property
    def tool_registry(self) -> ToolRegistry:
        """Return the orchestrator's ToolRegistry instance."""
        return self._tool_registry

    @property
    def tool_executor(self) -> ToolExecutor:
        """Return the orchestrator's ToolExecutor instance."""
        return self._tool_executor

    @property
    def agent_orchestrator(self) -> Any:
        """Return the orchestrator's AgentOrchestrator instance."""
        return self._agent_orchestrator

    def handle(
        self,
        message: str,
        history: list[dict[str, str]] | None = None,
        *,
        session_id: str | None = None,
        confirmed: bool = False,
        language: str | None = None,
    ) -> str:
        """Process turn: classify facts, resolve conflicts, record RAM session, retrieve context, execute tools, call Gemini."""
        cleaned = (message or "").strip()
        if not cleaned:
            raise GeminiServiceError("Message cannot be empty.")

        try:
            from frontend.services.language import normalize_spoken_transcript
            cleaned = normalize_spoken_transcript(cleaned)
        except Exception:
            pass

        # --- 1. Memory classification & conflict resolution (Isolated fault tolerance) ---
        try:
            classification = self._classifier.classify_utterance(cleaned)
            if classification.should_save:
                self._persist_memory(classification, user_utterance=cleaned)
        except Exception as exc:
            logger.exception("Memory pipeline classification or persistence failed: %s", exc)

        # --- 2. Record User Turn in SessionManager (RAM) ---
        try:
            if history and not self._session_mgr.get_history(session_id):
                for turn in history:
                    r = turn.get("role", "user")
                    c = turn.get("content", "")
                    if c:
                        self._session_mgr.add_message(r, c, session_id=session_id)

            self._session_mgr.add_message("user", cleaned, session_id=session_id)
        except Exception as exc:
            logger.exception("SessionManager failed to add user message: %s", exc)

        try:
            recent_history = self._session_mgr.get_recent_history(limit=8, session_id=session_id)
            if recent_history and recent_history[-1].get("content") == cleaned:
                recent_history = recent_history[:-1]
        except Exception as exc:
            logger.exception("SessionManager failed to retrieve recent history: %s", exc)
            recent_history = (history or [])[-8:]

        # --- 3. Context retrieval via ContextManager ---
        try:
            context_data = self._context_mgr.retrieve_context(cleaned)
            retrieved_memories = context_data.get("memories", [])
        except Exception as exc:
            logger.exception("ContextManager retrieval failed: %s", exc)
            retrieved_memories = []

        profile = self._profiles.get()
        memory_brief = _format_context_brief(profile, retrieved_memories)

        # Attach per-utterance language guidance
        if language:
            lang_norm = language.strip().lower()
            if lang_norm in ("en", "en-in"):
                memory_brief += (
                    "\n\nCURRENT UTTERANCE LANGUAGE: The user spoke English. "
                    "You MUST reply in clear English. Do NOT use Telugu."
                )
            elif lang_norm in ("te", "te-in"):
                memory_brief += (
                    "\n\nCURRENT UTTERANCE LANGUAGE: The user spoke Telugu. "
                    "You MUST reply in natural Telugu script (తెలుగు లిపి). Do NOT translate unless asked."
                )
            elif lang_norm in ("mixed", "te-en"):
                memory_brief += (
                    "\n\nCURRENT UTTERANCE LANGUAGE: The user spoke mixed Telugu+English. "
                    "Mirror their mixed Telugu+English naturally without forcing translation."
                )

        # --- 4. Gemini Service Generation with Tool Declarations ---
        tool_declarations = self._tool_registry.get_gemini_declarations()
        response_text: str | None = None
        function_calls: list[dict[str, Any]] = []

        try:
            gemini_res = self._gemini.generate_reply(
                cleaned,
                history=recent_history,
                memory_brief=memory_brief,
                tools=tool_declarations if tool_declarations else None,
            )
            if isinstance(gemini_res, tuple):
                response_text, function_calls = gemini_res
            else:
                response_text, function_calls = gemini_res, []
        except GeminiServiceError as exc:
            logger.warning("Gemini reply generation failed, attempting rule-based agent orchestrator: %s", exc)

        # Fallback to AgentOrchestrator if Gemini failed or produced nothing
        if not function_calls and not response_text:
            try:
                voice_reply, goal, plan = self._agent_orchestrator.process_goal_request(
                    cleaned, confirmed=confirmed, context_brief=memory_brief
                )
                if plan and plan.steps:
                    self._last_tools_executed = [s.tool_name for s in plan.steps]
                    self._session_mgr.add_message("assistant", voice_reply, session_id=session_id)
                    return voice_reply
            except Exception as plan_exc:
                logger.debug("Agent orchestrator fallback plan failed: %s", plan_exc)
            raise GeminiServiceError("Could not generate a reply or execute a fallback plan.")

        # --- 5. Iterative Multi-Step Tool Execution Loop (up to 5 iterations) ---
        max_tool_iterations = 5
        iteration = 0
        all_tools_executed: list[str] = []
        cumulative_tool_results: list[str] = []

        while function_calls and iteration < max_tool_iterations:
            iteration += 1
            from backend.tools.tool_schema import ToolRequest

            for fc in function_calls:
                tool_name = fc.get("name", "")
                args = fc.get("args", {})
                logger.info("Executing tool call request [iter %d]: %s(%s)", iteration, tool_name, args)
                all_tools_executed.append(tool_name)

                tool_req = ToolRequest(tool_name=tool_name, arguments=args)
                tool_res = self._tool_executor.execute(tool_req, confirmed=confirmed)

                if tool_res.metadata.get("needs_confirmation"):
                    prompt_text = tool_res.metadata.get(
                        "confirmation_prompt",
                        f"Action '{tool_name}' requires your confirmation. Proceed?",
                    )
                    self._session_mgr.add_message("assistant", prompt_text, session_id=session_id)
                    self._last_tools_executed = all_tools_executed
                    return prompt_text

                status_str = "SUCCESS" if tool_res.success else "FAILED"
                payload_str = str(tool_res.result) if tool_res.success else str(tool_res.error)
                cumulative_tool_results.append(
                    f"Step {len(cumulative_tool_results)+1} - Tool '{tool_name}' [{status_str}]: {payload_str}"
                )

            # Pass tool results back to Gemini to allow chaining subsequent actions (e.g. open -> focus -> type)
            tool_context = memory_brief + "\n\nExecuted Tool Progress:\n" + "\n".join(cumulative_tool_results)
            lang_inst = ""
            if language:
                ln = language.strip().lower()
                if ln in ("en", "en-in"):
                    lang_inst = "- Respond in clear English matching the user's utterance.\n"
                elif ln in ("te", "te-in"):
                    lang_inst = "- Respond in Telugu script (తెలుగు లిపి) matching the user's utterance.\n"
                elif ln in ("mixed", "te-en"):
                    lang_inst = "- Respond in mixed Telugu+English matching the user's utterance.\n"

            followup_prompt = (
                f"User request: '{cleaned}'.\n"
                f"Executed tool actions:\n" + "\n".join(cumulative_tool_results) + "\n\n"
                "Instructions:\n"
                "- If the user's intent is NOT yet completely fulfilled (for example: you opened an app and need to type text into it, or you need to focus, click, or play), call the next tool now.\n"
                "- If all required actions have been performed and verified, summarize the outcome in a natural, friendly reply without calling any more tools.\n"
                f"{lang_inst}"
            )

            # Pass tools only if more iterations remain
            pass_tools = tool_declarations if (tool_declarations and iteration < max_tool_iterations) else None
            followup_res = self._gemini.generate_reply(
                followup_prompt,
                history=recent_history,
                memory_brief=tool_context,
                tools=pass_tools,
            )
            if isinstance(followup_res, tuple):
                response_text, function_calls = followup_res
            else:
                response_text, function_calls = followup_res, []

        self._last_tools_executed = all_tools_executed

        if not response_text:
            response_text = "Action completed."

        # --- 6. Record Assistant Reply in SessionManager (RAM) ---
        try:
            self._session_mgr.add_message("assistant", response_text, session_id=session_id)
        except Exception as exc:
            logger.exception("SessionManager failed to add assistant response: %s", exc)

        return response_text

    def handle_stream(
        self,
        message: str,
        history: list[dict[str, str]] | None = None,
        *,
        session_id: str | None = None,
        language: str | None = None,
    ):
        """Process turn and stream Gemini sentence chunks as they generate."""
        cleaned = (message or "").strip()
        if not cleaned:
            raise GeminiServiceError("Message cannot be empty.")

        try:
            classification = self._classifier.classify_utterance(cleaned)
            if classification.should_save:
                self._persist_memory(classification, user_utterance=cleaned)
        except Exception as exc:
            logger.exception("Memory pipeline classification or persistence failed: %s", exc)

        try:
            if history and not self._session_mgr.get_history(session_id):
                for turn in history:
                    r = turn.get("role", "user")
                    c = turn.get("content", "")
                    if c:
                        self._session_mgr.add_message(r, c, session_id=session_id)
            self._session_mgr.add_message("user", cleaned, session_id=session_id)
        except Exception as exc:
            logger.exception("SessionManager failed to add user message: %s", exc)

        try:
            recent_history = self._session_mgr.get_recent_history(limit=8, session_id=session_id)
            if recent_history and recent_history[-1].get("content") == cleaned:
                recent_history = recent_history[:-1]
        except Exception as exc:
            recent_history = (history or [])[-8:]

        try:
            context_data = self._context_mgr.retrieve_context(cleaned)
            retrieved_memories = context_data.get("memories", [])
        except Exception as exc:
            retrieved_memories = []

        profile = self._profiles.get()
        memory_brief = _format_context_brief(profile, retrieved_memories)

        if language:
            lang_norm = language.strip().lower()
            if lang_norm in ("en", "en-in"):
                memory_brief += (
                    "\n\nCURRENT UTTERANCE LANGUAGE: The user spoke English. "
                    "You MUST reply in clear English. Do NOT use Telugu."
                )
            elif lang_norm in ("te", "te-in"):
                memory_brief += (
                    "\n\nCURRENT UTTERANCE LANGUAGE: The user spoke Telugu. "
                    "You MUST reply in natural Telugu script (తెలుగు లిపి). Do NOT translate unless asked."
                )
            elif lang_norm in ("mixed", "te-en"):
                memory_brief += (
                    "\n\nCURRENT UTTERANCE LANGUAGE: The user spoke mixed Telugu+English. "
                    "Mirror their mixed Telugu+English naturally without forcing translation."
                )

        full_reply_parts: list[str] = []
        for text_chunk in self._gemini.generate_reply_stream(cleaned, history=recent_history, memory_brief=memory_brief):
            full_reply_parts.append(text_chunk)
            yield text_chunk

        full_text = " ".join(full_reply_parts)
        try:
            self._session_mgr.add_message("assistant", full_text, session_id=session_id)
        except Exception as exc:
            logger.exception("SessionManager failed to add assistant streaming response: %s", exc)

    def clear_session(self, session_id: str | None = None) -> None:
        """Clear active RAM conversation history without deleting SQLite memories."""
        self._session_mgr.clear_session(session_id)

    def _persist_memory(self, classification: ClassificationResult, user_utterance: str) -> None:
        """Resolve conflict rules before mutating SQLite database tables."""
        category = classification.category
        key = classification.key
        content = classification.content

        if not category:
            return

        # Handle User Profile (PERSONAL category)
        if category == MemoryCategory.PERSONAL:
            if key == "display_name":
                self._profiles.set_display_name(str(content))
            elif key in {"profession", "favourite_language", "study_field", "notes"}:
                self._profiles.update(**{key: str(content)})
            return

        # Resolve conflict via MemoryConflictResolver (Rules 1-6)
        category_str = category.value if isinstance(category, MemoryCategory) else category
        existing_memories = self._memories.list(category=category_str)
        resolution = self._conflict_resolver.resolve(user_utterance, classification, existing_memories)

        if resolution.action == "UPDATE" and resolution.target_id is not None:
            logger.info("Updating memory id=%s (reason: %s)", resolution.target_id, resolution.reason)
            self._memories.update(
                resolution.target_id,
                content=content,
                importance=classification.confidence,
                priority=classification.priority,
            )
        elif resolution.action in {"CREATE", "PRESERVE_BOTH"}:
            logger.info("Creating new memory record (reason: %s)", resolution.reason)
            self._memories.create(
                category=category_str,
                key=key,
                content=content,
                importance=classification.confidence,
                priority=classification.priority,
            )
        elif resolution.action == "DUPLICATE":
            logger.info("Duplicate memory ignored (reason: %s)", resolution.reason)


def _format_context_brief(profile: Any, memories: list[dict[str, Any]]) -> str:
    """Consolidate user profile attributes and retrieved memories into a clean context text block."""
    parts: list[str] = []

    # Format user profile attributes
    if profile.display_name:
        parts.append(f"User's name: {profile.display_name}")
    if profile.profession:
        parts.append(f"Profession: {profile.profession}")
    if profile.favourite_language:
        parts.append(f"Favourite language: {profile.favourite_language}")
    if profile.study_field:
        parts.append(f"Studies: {profile.study_field}")
    if profile.notes:
        parts.append(f"Profile notes: {profile.notes}")

    # Format retrieved memory items (dictionaries produced by ContextManager)
    for m in memories:
        category = m.get("category", "")
        key = m.get("key")
        content = m.get("content")

        key_str = f" ({key})" if key else ""
        if isinstance(content, dict):
            content_str = ", ".join(f"{k}={v}" for k, v in content.items())
        else:
            content_str = str(content)

        parts.append(f"[{category.upper()}]{key_str}: {content_str}")

    if not parts:
        parts.append("User identity: Primary user of Hey Luck AI (a software developer and builder).")

    return "Retrieved Relevant Memories and User Profile:\n" + "\n".join(f"- {p}" for p in parts)


@lru_cache
def get_chat_orchestrator() -> ChatOrchestrator:
    """Reuse one orchestrator per process (singleton pattern)."""
    return ChatOrchestrator()
