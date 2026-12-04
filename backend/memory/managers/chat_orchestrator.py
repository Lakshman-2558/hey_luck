"""Turn orchestrator: profile memory + structured classifier + ConflictResolver + ContextManager + Gemini.

Manages the complete pipeline flow of a user message:
1. Classifies the message (save/ignore/update decision via MemoryClassifier).
2. Resolves entity identity & update intent via MemoryConflictResolver (Rules 1-6).
3. Records short-term RAM turns via SessionManager.
4. Retrieves relevant long-term context via ContextManager.
5. Generates the final AI response via AIProvider.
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
from backend.ai import AIProvider, AIProviderError, get_ai_manager
from backend.memory.retrieval.retriever import MemoryRetrievalService
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tools import register_default_tools

logger = get_logger(__name__)


class ChatOrchestrator:
    """Handles turn pipeline with ConflictResolver, SessionManager, ContextManager, Gemini, and ToolEngine."""

    def __init__(
        self,
        ai_provider: AIProvider | None = None,
        memory_repository: MemoryRepository | None = None,
        context_manager: ContextManager | None = None,
        session_manager: SessionManager | None = None,
        conflict_resolver: MemoryConflictResolver | None = None,
        tool_registry: ToolRegistry | None = None,
        tool_executor: ToolExecutor | None = None,
        agent_orchestrator: Any | None = None,
        gemini_service: Any | None = None,
        memory_retriever: MemoryRetrievalService | None = None,
        rag_service: Any | None = None,
        kg_service: Any | None = None,
    ) -> None:
        self._memories = memory_repository or MemoryRepository()
        self._profiles = ProfileRepository(db_path=getattr(self._memories, "_db_path", None))
        self._provider = ai_provider or gemini_service or get_ai_manager()
        self._classifier = MemoryClassifier(ai_provider=self._provider)
        self._context_mgr = context_manager or ContextManager(
            repository=self._memories,
            retriever=memory_retriever,
            rag_service=rag_service,
            kg_service=kg_service,
        )
        self._session_mgr = session_manager or SessionManager()
        self._conflict_resolver = conflict_resolver or MemoryConflictResolver()
        self._rag_service = rag_service
        self._kg_service = kg_service

        # Tool Engine & Agent Engine integration
        self._tool_registry = tool_registry or register_default_tools(ToolRegistry())
        self._tool_executor = tool_executor or ToolExecutor(registry=self._tool_registry)
        from backend.agent.agent_orchestrator import AgentOrchestrator
        self._agent_orchestrator = agent_orchestrator or AgentOrchestrator(
            ai_provider=self._provider,
            executor=None,
        )
        self._last_tools_executed: list[str] = []
        self._pending_confirmation: dict[str, Any] | None = None

        # Fast-Path Router for deterministic commands (< 1ms)
        from backend.voice.fast_path import FastPathRouter
        self._fast_path = FastPathRouter(tool_executor=self._tool_executor)

        # Background ThreadPool for non-blocking long-term memory extraction
        import concurrent.futures
        self._memory_executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="MemoryBGWorker",
        )

    def _async_process_memory(self, utterance: str) -> concurrent.futures.Future | None:
        """Asynchronously classify and persist memory off the response critical path."""
        from backend.memory.extraction.rule_engine import pre_screen
        fast_rule = pre_screen(utterance)
        if fast_rule is not None and not fast_rule.should_save:
            return None

        def _worker() -> None:
            try:
                classification = self._classifier.classify_utterance(utterance)
                if classification and classification.should_save:
                    self._persist_memory(classification, user_utterance=utterance)
            except Exception as exc:
                logger.exception("[MEMORY-BG] Memory classification or persistence failed: %s", exc)

        try:
            return self._memory_executor.submit(_worker)
        except Exception as exc:
            logger.warning("[MEMORY-BG] Failed dispatching memory worker: %s", exc)
            return None

    def flush_memory_workers(self, timeout: float = 2.0) -> None:
        """Wait for pending background memory tasks to finish (useful in tests)."""
        try:
            fut = self._memory_executor.submit(lambda: None)
            fut.result(timeout=timeout)
        except Exception:
            pass

    @property
    def _gemini(self) -> AIProvider:
        """Backwards compatibility property."""
        return self._provider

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

    @property
    def pending_confirmation(self) -> dict[str, Any] | None:
        """Return currently pending tool confirmation if any."""
        return self._pending_confirmation

    def handle(
        self,
        message: str,
        history: list[dict[str, str]] | None = None,
        *,
        session_id: str | None = None,
        confirmed: bool = False,
        language: str | None = None,
        on_acknowledgment: Any | None = None,
        fast_path: bool = False,
    ) -> str:
        """Process turn: classify facts, resolve conflicts, record RAM session, retrieve context, execute tools, call Gemini."""
        import concurrent.futures
        cleaned = (message or "").strip()
        if not cleaned:
            raise AIProviderError("Message cannot be empty.")

        # Check for BLACKOUT mode
        from backend.security.manager import get_security_manager
        from backend.security.types import PrivacyBlackoutError
        sec_mgr = get_security_manager()
        if sec_mgr.is_blackout:
            logger.warning("[ORCH] Turn rejected: Central Security is in BLACKOUT mode.")
            raise PrivacyBlackoutError("Cloud AI queries are blocked in BLACKOUT mode.")

        # Central Sanitization
        try:
            cleaned = sec_mgr.sanitizer.sanitize(cleaned)
        except Exception:
            pass

        # --- Handle Pending Tool Confirmation (Rule: One approval executes exactly once) ---
        if self._pending_confirmation:
            pending = self._pending_confirmation
            lower_msg = cleaned.lower().strip(" .!?,:;")

            affirmative_tokens = (
                "yes", "yeah", "yep", "sure", "proceed", "continue", "ok", "okay",
                "confirm", "do it", "go ahead", "start", "allow",
                "అవును", "సరే", "చెయ్యి", "ముందుకు సాగండి", "హా",
                "हाँ", "हां", "ठीक है", "शुरू करो", "आगे बढ़ो", "करो"
            )
            negative_tokens = (
                "no", "nope", "cancel", "stop", "dont", "don't", "deny",
                "వద్దు", "ఆపు", "రద్దు",
                "नहीं", "रोको", "रद्द करो", "मत करो"
            )

            is_affirmative = any(tok == lower_msg or lower_msg.startswith(tok + " ") or f" {tok} " in f" {lower_msg} " for tok in affirmative_tokens)
            is_negative = any(tok == lower_msg or lower_msg.startswith(tok + " ") or f" {tok} " in f" {lower_msg} " for tok in negative_tokens)

            if is_affirmative:
                self._pending_confirmation = None
                tool_name = pending["tool_name"]
                args = pending.get("arguments", {})

                if tool_name == "start_camera":
                    try:
                        from backend.tools.tools.camera_tools import get_camera_service
                        get_camera_service().request_permission(granted_by="user_confirmation")
                    except Exception:
                        pass

                from backend.tools.tool_schema import ToolRequest
                tool_req = ToolRequest(tool_name=tool_name, arguments=args)
                tool_res = self._tool_executor.execute(tool_req, confirmed=True)

                self._session_mgr.add_message("user", cleaned, session_id=session_id)
                self._last_tools_executed = [tool_name]

                if tool_res.success:
                    if tool_name == "start_camera":
                        reply = "Camera started successfully and is now ACTIVE."
                    else:
                        reply = f"Action '{tool_name}' confirmed and completed successfully."
                else:
                    reply = f"Action '{tool_name}' failed: {tool_res.error}"

                self._session_mgr.add_message("assistant", reply, session_id=session_id)
                return reply

            elif is_negative:
                self._pending_confirmation = None
                tool_name = pending["tool_name"]
                reply = f"Action '{tool_name}' was cancelled."
                self._session_mgr.add_message("user", cleaned, session_id=session_id)
                self._session_mgr.add_message("assistant", reply, session_id=session_id)
                return reply
            else:
                self._pending_confirmation = None

        # --- 1. Deterministic Fast Path (< 1ms execution) ---
        if fast_path:
            fast_res = self._fast_path.evaluate(cleaned, language=language)
            if fast_res.matched:
                logger.info("[ORCH] Turn served via Fast Path: tool=%s", fast_res.tool_name)
                self._last_tools_executed = [fast_res.tool_name] if fast_res.tool_name else []
                self._session_mgr.add_message("user", cleaned, session_id=session_id)
                self._session_mgr.add_message("assistant", fast_res.spoken_reply, session_id=session_id)
                return fast_res.spoken_reply

        # --- 2. Memory classification & conflict resolution (Dispatched to background) ---
        mem_fut = self._async_process_memory(cleaned)
        if mem_fut:
            try:
                # Fast timeout: if it was a quick local rule or test mock, wait up to 10ms so tests see DB state immediately
                mem_fut.result(timeout=0.01)
            except concurrent.futures.TimeoutError:
                pass

        # --- 3. Record User Turn in SessionManager (RAM) ---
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

        # Attach RAG document context if available
        try:
            rag_context = self._context_mgr.retrieve_rag_context(cleaned)
            if rag_context:
                memory_brief += f"\n\n{rag_context}"
        except Exception as exc:
            logger.warning("RAG context retrieval failed: %s", exc)

        # Attach Knowledge Graph context if available
        try:
            kg_context = self._context_mgr.retrieve_graph_context(cleaned)
            if kg_context:
                memory_brief += f"\n\n{kg_context}"
        except Exception as exc:
            logger.warning("Knowledge Graph context retrieval failed: %s", exc)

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

        # Attach in-memory camera observation if available
        try:
            from backend.tools.execution_context import ExecutionContext
            exec_ctx = ExecutionContext.get_instance()
            cam_desc = exec_ctx.get_last_camera_description()
            if cam_desc and cam_desc.strip():
                cam_text = exec_ctx.get_last_camera_extracted_text()
                text_info = f"\nExtracted Text: {cam_text}" if cam_text else ""
                memory_brief += f"\n\nCURRENT IN-MEMORY CAMERA IMAGE OBSERVATION:\n{cam_desc}{text_info}"
        except Exception as cam_exc:
            logger.debug("Failed attaching camera observation to memory brief: %s", cam_exc)

        # Check if user request is an Image -> Text action task (e.g. 'Open Notepad and write the text in the image')
        lower_cleaned = cleaned.lower()
        is_image_dep = any(
            p in lower_cleaned
            for p in (
                "in the image", "in the photo", "from the image", "from the photo",
                "in the picture", "from the picture", "from the camera", "image text", "photo text"
            )
        )
        is_write_intent = any(w in lower_cleaned for w in ("write", "type", "put", "insert", "copy"))

        if is_image_dep and is_write_intent:
            from backend.tools.execution_context import ExecutionContext
            try:
                from backend.api.routes.stream import broadcast_agent_state_sync
            except Exception:
                broadcast_agent_state_sync = lambda *args, **kwargs: None

            broadcast_agent_state_sync("PLANNING")
            exec_ctx = ExecutionContext.get_instance()
            extracted_text = exec_ctx.get_last_camera_extracted_text()
            ocr_success = exec_ctx.is_last_camera_ocr_success()

            # If not yet extracted, try OCR now on in-memory frame if present
            if not ocr_success or not extracted_text:
                raw_frame = exec_ctx.get_last_camera_frame()
                if raw_frame:
                    from backend.vision.ocr import CompositeOCREngine
                    ocr_res = CompositeOCREngine().extract_text(raw_frame)
                    if ocr_res.is_available and ocr_res.text.strip():
                        extracted_text = ocr_res.text.strip()
                        ocr_success = True
                        exec_ctx.set_camera_frame(
                            raw_frame,
                            exec_ctx.get_last_camera_description() or "",
                            extracted_text,
                            ocr_success=True,
                        )

            # Truthful failure if text could not be extracted: NEVER invent visual text
            if not ocr_success or not extracted_text or not extracted_text.strip():
                reply = "I couldn't reliably read the text in the image, so I didn't type anything."
                logger.info("[IMAGE_TEXT_TASK] OCR extraction failed or empty; refusing to type fabricated text.")
                exec_ctx.clear_camera_frame()
                broadcast_agent_state_sync("SPEAKING")
                self._session_mgr.add_message("assistant", reply, session_id=session_id)
                return reply

            target_app = "Notepad"
            if "word" in lower_cleaned:
                target_app = "Word"

            goal_desc = f"Open {target_app} and type: {extracted_text}"
            logger.info("[IMAGE_TEXT_TASK] Delegating to AgentOrchestrator with exact extracted text (%d chars)", len(extracted_text))
            broadcast_agent_state_sync("EXECUTING", {"app": target_app})

            voice_reply, goal, plan = self._agent_orchestrator.process_goal_request(
                goal_desc, confirmed=True
            )

            # Clear camera frame from RAM after task completion to prevent leaks into later requests
            exec_ctx.clear_camera_frame()

            if plan and plan.steps:
                self._last_tools_executed = [s.tool_name for s in plan.steps]

            broadcast_agent_state_sync("SPEAKING")
            self._session_mgr.add_message("assistant", voice_reply, session_id=session_id)
            return voice_reply

        # --- 4. AI Provider Generation with Tool Declarations ---
        try:
            from backend.api.routes.stream import broadcast_agent_state_sync
            broadcast_agent_state_sync("THINKING")
        except Exception:
            pass

        tool_declarations = self._tool_registry.get_gemini_declarations()
        response_text: str | None = None
        function_calls: list[dict[str, Any]] = []
        generation_exc: Exception | None = None

        try:
            ai_res = self._provider.generate_reply(
                cleaned,
                history=recent_history,
                memory_brief=memory_brief,
                tools=tool_declarations if tool_declarations else None,
            )
            if isinstance(ai_res, tuple):
                response_text, function_calls = ai_res
            else:
                response_text, function_calls = ai_res, []
        except AIProviderError as exc:
            generation_exc = exc
            logger.warning("AI reply generation failed, attempting rule-based agent orchestrator: %s", exc)

        # Fallback to AgentOrchestrator if AI provider failed or produced nothing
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
            if generation_exc:
                raise generation_exc
            raise AIProviderError("Could not generate a reply or execute a fallback plan.")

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
                try:
                    from backend.api.routes.stream import broadcast_agent_state_sync
                    broadcast_agent_state_sync("EXECUTING", {"tool": tool_name})
                except Exception:
                    pass

                tool_req = ToolRequest(tool_name=tool_name, arguments=args)
                tool_res = self._tool_executor.execute(tool_req, confirmed=confirmed)

                if tool_res.metadata.get("needs_confirmation"):
                    prompt_text = tool_res.metadata.get(
                        "confirmation_prompt",
                        f"Action '{tool_name}' requires your confirmation. Proceed?",
                    )
                    self._pending_confirmation = {
                        "tool_name": tool_name,
                        "arguments": args,
                        "session_id": session_id,
                    }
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
            followup_res = self._provider.generate_reply(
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

        try:
            from backend.api.routes.stream import broadcast_agent_state_sync
            broadcast_agent_state_sync("SPEAKING")
        except Exception:
            pass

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
        fast_path: bool = False,
    ):
        """Process turn and stream Gemini sentence chunks as they generate."""
        cleaned = (message or "").strip()
        if not cleaned:
            raise AIProviderError("Message cannot be empty.")

        # --- 1. Deterministic Fast Path (< 1ms execution) ---
        if fast_path:
            fast_res = self._fast_path.evaluate(cleaned, language=language)
            if fast_res.matched:
                logger.info("[ORCH STREAM] Turn served via Fast Path: tool=%s", fast_res.tool_name)
                self._last_tools_executed = [fast_res.tool_name] if fast_res.tool_name else []
                self._session_mgr.add_message("user", cleaned, session_id=session_id)
                self._session_mgr.add_message("assistant", fast_res.spoken_reply, session_id=session_id)
                yield fast_res.spoken_reply
                return

        # --- 2. Memory classification & conflict resolution (Dispatched to background) ---
        mem_fut = self._async_process_memory(cleaned)
        if mem_fut:
            try:
                mem_fut.result(timeout=0.01)
            except concurrent.futures.TimeoutError:
                pass

        # --- 3. Record User Turn in SessionManager (RAM) ---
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
        for text_chunk in self._provider.generate_reply_stream(cleaned, history=recent_history, memory_brief=memory_brief):
            full_reply_parts.append(text_chunk)
            yield text_chunk

        full_text = " ".join(full_reply_parts)
        try:
            self._session_mgr.add_message("assistant", full_text, session_id=session_id)
        except Exception as exc:
            logger.exception("SessionManager failed to add assistant streaming response: %s", exc)

    def clear_session(self, session_id: str | None = None) -> None:
        """Clear active RAM conversation history without deleting SQLite memories."""
        self._pending_confirmation = None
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


def reset_chat_orchestrator() -> None:
    """Reset the cached chat orchestrator instance (for testing)."""
    get_chat_orchestrator.cache_clear()

