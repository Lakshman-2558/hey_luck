"""Turn orchestrator: profile memory + structured classifier + ConflictResolver + ContextManager + Gemini.

Manages the complete pipeline flow of a user message:
1. Classifies the message (save/ignore/update decision via MemoryClassifier).
2. Resolves entity identity & update intent via MemoryConflictResolver (Rules 1-6).
3. Records short-term RAM turns via SessionManager.
4. Retrieves relevant long-term context via ContextManager.
5. Generates the final AI response via AIProvider.
"""

from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime, timezone
from functools import lru_cache
import json
from pathlib import Path
import time
from typing import Any, Literal

from pydantic import BaseModel, Field

from backend.agent.task_state import TaskExecutionRecord, TaskState, TaskStateManager, get_task_state_manager
from backend.core.language_policy import build_turn_language_directive, format_policy_message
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
from backend.memory.storage.session_repository import SessionRepository
from backend.memory.storage.storage import MemoryRepository
from backend.ai import (
    AIProvider,
    AIProviderError,
    IntentCategory,
    IntentRoute,
    IntentRouter,
    ModelProfileName,
    TaskClassification,
    TaskRouter,
    TransactionalContext,
    build_routing_kwargs,
    build_transactional_context,
    get_ai_manager,
    is_retry_or_continue_cue,
    merge_transactional_clarification,
    select_tool_declarations,
)
from backend.memory.retrieval.retriever import MemoryRetrievalService
from backend.security.token_auth import resolve_auth_device_id, resolve_session_owner
from backend.tools.execution_context import ExecutionContext
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tools import register_default_tools

logger = get_logger(__name__)


class TurnEvaluation(BaseModel):
    """Structured classification of an assistant turn without tool calls."""

    turn_status: Literal["FINAL_ANSWER", "NEEDS_CONTINUATION", "NEEDS_USER_INPUT"] = Field(
        default="FINAL_ANSWER",
        description=(
            "FINAL_ANSWER if the response directly answers or completes the request; "
            "NEEDS_CONTINUATION if it only acknowledges/promises work to do next; "
            "NEEDS_USER_INPUT if it asks the user a clarifying question."
        ),
    )
    acknowledgment_text: str = Field(
        default="",
        description="Optional short acknowledgment or progress message to surface before continuing.",
    )
    clarification_question: str = Field(
        default="",
        description="Clarifying question when turn_status is NEEDS_USER_INPUT.",
    )
    reason: str = Field(default="", description="Brief rationale for classification.")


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
        task_state_manager: TaskStateManager | None = None,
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
        raw_db_path = getattr(self._memories, "_db_path", None)
        mem_db_path = raw_db_path if isinstance(raw_db_path, (Path, str)) else None
        if session_manager is not None:
            cand_repo = getattr(session_manager, "repository", None)
            self._session_repo: SessionRepository | None = cand_repo if isinstance(cand_repo, SessionRepository) else None
            self._session_mgr = session_manager
        else:
            cand_task_repo = (
                getattr(task_state_manager, "repository", None)
                if task_state_manager is not None
                else None
            )
            self._session_repo = (
                cand_task_repo
                if isinstance(cand_task_repo, SessionRepository)
                else SessionRepository(db_path=mem_db_path)
            )
            self._session_mgr = SessionManager(session_repository=self._session_repo)

        self._conflict_resolver = conflict_resolver or MemoryConflictResolver()
        self._rag_service = rag_service
        self._kg_service = kg_service

        # Tool Engine & Agent Engine integration
        self._tool_registry = tool_registry or register_default_tools(ToolRegistry())
        self._tool_executor = tool_executor or ToolExecutor(registry=self._tool_registry)
        from backend.agent.agent_orchestrator import AgentOrchestrator
        self._agent_orchestrator = agent_orchestrator or AgentOrchestrator(
            ai_provider=self._provider,
            tool_registry=self._tool_registry,
            tool_executor=self._tool_executor,
        )
        self._last_tools_executed: list[str] = []
        self._tools_by_session: dict[str, list[str]] = {}
        self._last_intent_route: IntentRoute | None = None
        self._routes_by_session: dict[str, IntentRoute] = {}
        self._transactional_by_session: dict[str, dict[str, Any]] = {}
        self._last_session_id: str = "default"
        self._fallback_pending_confirmations: dict[str, dict[str, Any]] = {}
        self._task_mgr: TaskStateManager = task_state_manager or TaskStateManager(
            session_repository=self._session_repo,
        )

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
        return list(self._tools_by_session.get(self._last_session_id, self._last_tools_executed))

    def get_last_tools_executed(self, session_id: str | None = None) -> list[str]:
        """Return tools executed in the most recent turn for ``session_id``."""
        sid = (session_id or "").strip() or self._last_session_id
        return list(self._tools_by_session.get(sid, []))

    def _set_tools_executed(self, session_id: str, tools: list[str]) -> None:
        self._last_tools_executed = list(tools)
        self._tools_by_session[session_id] = list(tools)

    @property
    def session_repository(self) -> SessionRepository | None:
        """Return the underlying SessionRepository when persistent sessions are active."""
        return self._session_repo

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

    def _get_pending_confirmation(self, session_id: str, owner_id: str | None = None) -> dict[str, Any] | None:
        if hasattr(self._session_mgr, "get_pending_confirmation"):
            try:
                res = self._session_mgr.get_pending_confirmation(session_id, owner_id=owner_id)
                if isinstance(res, dict) or res is None:
                    return res
            except PermissionError:
                raise
            except Exception:
                pass
        return self._fallback_pending_confirmations.get(session_id)

    def _set_pending_confirmation(
        self,
        session_id: str,
        value: dict[str, Any] | None,
        owner_id: str = "local",
    ) -> None:
        if hasattr(self._session_mgr, "set_pending_confirmation"):
            try:
                self._session_mgr.set_pending_confirmation(session_id, value, owner_id=owner_id)
                return
            except Exception:
                pass
        if value is None:
            self._fallback_pending_confirmations.pop(session_id, None)
        else:
            self._fallback_pending_confirmations[session_id] = dict(value)

    @property
    def pending_confirmation(self) -> dict[str, Any] | None:
        """Return currently pending tool confirmation if any."""
        return self._get_pending_confirmation(self._last_session_id)

    @pending_confirmation.setter
    def pending_confirmation(self, value: dict[str, Any] | None) -> None:
        sid = str(value.get("session_id") or self._last_session_id) if isinstance(value, dict) else self._last_session_id
        self._set_pending_confirmation(sid, value)

    @property
    def _pending_confirmation(self) -> dict[str, Any] | None:
        return self.pending_confirmation

    @_pending_confirmation.setter
    def _pending_confirmation(self, value: dict[str, Any] | None) -> None:
        self.pending_confirmation = value

    def _resolve_session_and_owner(
        self,
        session_id: str | None,
        auth_context: Any | None,
    ) -> tuple[str, str]:
        owner_id = resolve_session_owner(auth_context)
        device_id = resolve_auth_device_id(auth_context)
        clean_sid = (session_id or "").strip()
        sid = clean_sid if clean_sid else ("default" if owner_id == "local" else f"default:{owner_id}")
        if hasattr(self._session_mgr, "ensure_session"):
            try:
                try:
                    self._session_mgr.ensure_session(sid, owner_id=owner_id, device_id=device_id)
                except TypeError:
                    self._session_mgr.ensure_session(sid, owner_id=owner_id)
            except PermissionError:
                raise
            except Exception as exc:
                logger.debug("SessionManager ensure_session skipped cleanly: %s", exc)
        exec_ctx = ExecutionContext.for_session(sid)
        exec_ctx.set_metadata("owner_id", owner_id)
        if not exec_ctx.is_hydrated and hasattr(self._session_mgr, "get_context_snapshot"):
            try:
                snap = self._session_mgr.get_context_snapshot(sid, owner_id=owner_id)
                if isinstance(snap, dict) and snap:
                    exec_ctx.load_persistent_dict(snap)
                else:
                    exec_ctx.mark_hydrated()
            except PermissionError:
                raise
            except Exception:
                exec_ctx.mark_hydrated()
        self._last_session_id = sid
        return sid, owner_id

    def _persist_session_context(self, sid: str, owner_id: str) -> None:
        if hasattr(self._session_mgr, "save_context_snapshot"):
            try:
                snap = ExecutionContext.for_session(sid).to_persistent_dict()
                self._session_mgr.save_context_snapshot(sid, snap, owner_id=owner_id)
            except Exception as exc:
                logger.debug("Skipping context snapshot persistence: %s", exc)

    def _record_user_turn(
        self,
        sid: str,
        cleaned: str,
        *,
        owner_id: str,
        client_message_id: str | None = None,
    ) -> None:
        try:
            self._session_mgr.add_message(
                "user",
                cleaned,
                session_id=sid,
                owner_id=owner_id,
                client_message_id=client_message_id,
            )
        except TypeError:
            self._session_mgr.add_message("user", cleaned, session_id=sid)

    def _record_assistant_turn(
        self,
        sid: str,
        content: str,
        *,
        owner_id: str,
        client_message_id: str | None = None,
        tools_used: list[str] | None = None,
        clarification_pending: bool = False,
    ) -> None:
        meta: dict[str, Any] | None = None
        if client_message_id:
            meta = {
                "reply_to_client_message_id": client_message_id,
                "tools_used": list(tools_used or []),
                "clarification_pending": clarification_pending,
            }
        try:
            self._session_mgr.add_message(
                "assistant",
                content,
                session_id=sid,
                owner_id=owner_id,
                metadata=meta,
            )
        except TypeError:
            self._session_mgr.add_message("assistant", content, session_id=sid)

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
        auth_context: Any | None = None,
        client_message_id: str | None = None,
    ) -> str:
        """Process turn: classify facts, resolve conflicts, persist session, retrieve context, execute tools."""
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

        # Strict Central Sanitization (never silently swallow failures)
        cleaned = self._sanitize_text_safely(cleaned, sec_mgr=sec_mgr)

        sid, owner_id = self._resolve_session_and_owner(session_id, auth_context)
        lock = self._session_mgr.get_session_lock(sid) if hasattr(self._session_mgr, "get_session_lock") else nullcontext()

        with lock:
            with ExecutionContext.bind_session(sid):
                reply = self._handle_locked(
                    cleaned=cleaned,
                    history=history,
                    session_id=sid,
                    owner_id=owner_id,
                    confirmed=confirmed,
                    language=language,
                    on_acknowledgment=on_acknowledgment,
                    fast_path=fast_path,
                    auth_context=auth_context,
                    client_message_id=client_message_id,
                    sec_mgr=sec_mgr,
                )
                self._persist_session_context(sid, owner_id)
                return reply

    def _handle_locked(
        self,
        *,
        cleaned: str,
        history: list[dict[str, str]] | None,
        session_id: str,
        owner_id: str,
        confirmed: bool,
        language: str | None,
        on_acknowledgment: Any | None,
        fast_path: bool,
        auth_context: Any | None,
        client_message_id: str | None,
        sec_mgr: Any,
    ) -> str:
        import concurrent.futures

        if client_message_id and hasattr(self._session_mgr, "check_duplicate_reply"):
            duplicate = self._session_mgr.check_duplicate_reply(session_id, client_message_id)
            if duplicate is not None:
                self._set_tools_executed(session_id, list(duplicate.get("tools_used") or []))
                return str(duplicate["reply"])

        self._set_tools_executed(session_id, [])

        # --- Handle Pending Tool Confirmation (Rule: Bound to goal_id, target_item, TTL; never execute stale actions) ---
        pending_reply, pending_handled = self._resolve_pending_confirmation_turn(
            session_id=session_id,
            owner_id=owner_id,
            cleaned=cleaned,
            auth_context=auth_context,
            client_message_id=client_message_id,
        )
        if pending_handled:
            return str(pending_reply or "")

        # --- Check Waiting Clarification Task (superseding goal cancels stale task cleanly) ---
        resumed_task, effective_request, wait_reply = self._resolve_waiting_clarification_turn(
            session_id=session_id,
            owner_id=owner_id,
            cleaned=cleaned,
            language=language,
            client_message_id=client_message_id,
        )
        if wait_reply is not None:
            return wait_reply

        # --- 1. Deterministic Fast Path (< 1ms execution) ---
        if fast_path and resumed_task is None:
            fast_res = self._fast_path.evaluate(cleaned, language=language, auth_context=auth_context)
            if fast_res.matched:
                logger.info("[ORCH] Turn served via Fast Path: tool=%s", fast_res.tool_name)
                tools_used = [fast_res.tool_name] if fast_res.tool_name else []
                self._set_tools_executed(session_id, tools_used)
                self._record_user_turn(session_id, cleaned, owner_id=owner_id, client_message_id=client_message_id)
                self._record_assistant_turn(
                    session_id,
                    fast_res.spoken_reply,
                    owner_id=owner_id,
                    client_message_id=client_message_id,
                    tools_used=tools_used,
                )
                task_rec = self._task_mgr.start_task(session_id, cleaned, owner_id=owner_id)
                self._task_mgr.mark_completed(task_rec.task_id, result=fast_res.spoken_reply)
                return fast_res.spoken_reply

        task_rec = resumed_task or self._task_mgr.start_task(session_id, cleaned, owner_id=owner_id)
        self._task_mgr.mark_running(task_rec.task_id)

        # --- 2. Memory classification & conflict resolution (Dispatched to background) ---
        mem_fut = self._async_process_memory(cleaned)
        if mem_fut:
            try:
                # Fast timeout: if it was a quick local rule or test mock, wait up to 10ms so tests see DB state immediately
                mem_fut.result(timeout=0.01)
            except concurrent.futures.TimeoutError:
                pass

        # --- 3. Record User Turn in SessionManager ---
        try:
            if history and not self._session_mgr.get_history(session_id):
                for turn in history:
                    r = turn.get("role", "user")
                    c = turn.get("content", "")
                    if c:
                        self._session_mgr.add_message(r, c, session_id=session_id)

            self._record_user_turn(session_id, cleaned, owner_id=owner_id, client_message_id=client_message_id)
        except Exception as exc:
            logger.exception("SessionManager failed to add user message: %s", exc)

        try:
            recent_history = self._session_mgr.get_recent_history(limit=8, session_id=session_id)
            if recent_history and recent_history[-1].get("content") == cleaned:
                recent_history = recent_history[:-1]
            recent_history = [
                t for t in recent_history
                if not (
                    str(t.get("role") or "").strip().lower() != "user"
                    and self._looks_like_malformed_tool_json(str(t.get("content") or ""))
                )
            ]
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
        # Attach authoritative per-utterance language policy (Roman Telugu default for Telugu)
        memory_brief += "\n\n" + build_turn_language_directive(cleaned, language)

        # Attach in-memory camera observation if available, or auto-capture on visual questions
        cam_desc = ""
        try:
            from backend.tools.execution_context import ExecutionContext
            exec_ctx = ExecutionContext.get_instance()
            cam_desc = (exec_ctx.get_last_camera_description() or "").strip()
            cam_text = exec_ctx.get_last_camera_extracted_text()

            if self._is_visual_camera_question(cleaned) and not getattr(sec_mgr, "is_blackout", False):
                from backend.tools.tools.camera_tools import _broadcast_camera_state, get_camera_service

                cam_svc = get_camera_service()
                if not cam_svc.is_active and not cam_desc and cam_svc.has_permission():
                    # Prefer pulling a fresh frame from the connected desktop Live Vision UI first
                    # (avoids OpenCV/NumPy & Windows webcam exclusive-lock conflicts)
                    try:
                        from backend.tools.tools.camera_tools import request_live_camera_frame

                        live_frame = request_live_camera_frame(timeout_sec=5.0, session_id=session_id)
                        if live_frame is not None and live_frame.has_content():
                            from backend.ai import get_ai_manager
                            from backend.vision.analyzer import VisionAnalyzer

                            analyzer = cam_svc.vision_analyzer or VisionAnalyzer(provider=get_ai_manager())
                            analysis = analyzer.analyze_camera_frame(live_frame, prompt=cleaned)
                            obs_desc = (getattr(analysis, "description", "") or "").strip()
                            obs_ocr = (getattr(analysis, "ocr_text", "") or "").strip()
                            if obs_desc:
                                cam_desc = obs_desc
                                cam_text = obs_ocr or cam_text
                                exec_ctx.set_camera_frame(None, obs_desc, obs_ocr, ocr_success=bool(obs_ocr))
                    except Exception as live_exc:
                        logger.debug("Live UI camera frame pull skipped: %s", live_exc)

                    if not cam_desc:
                        try:
                            if cam_svc.start():
                                _broadcast_camera_state(
                                    cam_svc.state.value,
                                    True,
                                    device=(
                                        cam_svc.current_device.device_info.model_dump()
                                        if cam_svc.current_device
                                        else None
                                    ),
                                    source="auto_visual_question",
                                )
                        except Exception as start_exc:
                            logger.debug("Auto-start permitted camera skipped: %s", start_exc)

                if cam_svc.is_active:
                    try:
                        obs = cam_svc.observe_and_analyze(prompt=cleaned)
                        if obs.status == "success" and obs.analysis is not None:
                            obs_desc = (getattr(obs.analysis, "description", "") or "").strip()
                            obs_ocr = (getattr(obs.analysis, "ocr_text", "") or "").strip()
                            if obs_desc:
                                cam_desc = obs_desc
                                cam_text = obs_ocr or cam_text
                                exec_ctx.set_camera_frame(
                                    None,
                                    obs_desc,
                                    obs_ocr,
                                    ocr_success=bool(obs_ocr),
                                )
                    except Exception as obs_exc:
                        logger.debug("Auto camera observation capture failed: %s", obs_exc)
                elif not cam_desc:
                    memory_brief += (
                        "\n\nCAMERA STATUS: Integrated camera is available via the start_camera / "
                        "analyze_camera_frame tools, but is currently OFF pending user permission. "
                        "Do NOT claim you lack camera access; offer to turn on the camera or call start_camera."
                    )

            if cam_desc:
                text_info = f"\nExtracted Text: {cam_text}" if cam_text else ""
                memory_brief += f"\n\nCURRENT IN-MEMORY CAMERA IMAGE OBSERVATION:\n{cam_desc}{text_info}"
        except Exception as cam_exc:
            logger.debug("Failed attaching camera observation to memory brief: %s", cam_exc)

        # Guard ambiguous Amazon search requests before invoking the LLM or reusing stale queries
        if self._is_ambiguous_amazon_search(cleaned) and not self._has_resolved_product_context(
            recent_history, cam_desc
        ):
            clarify_q = "What would you like me to search for on Amazon?"
            self._task_mgr.mark_waiting_for_input(task_rec.task_id, clarify_q)
            self._set_tools_executed(session_id, [])
            self._record_assistant_turn(
                session_id,
                clarify_q,
                owner_id=owner_id,
                client_message_id=client_message_id,
                clarification_pending=True,
            )
            return clarify_q

        browser_brief = ""
        active_browser = False
        try:
            from backend.browser.session_manager import get_browser_session_manager
            br_mgr = get_browser_session_manager()
            br_mgr.update_goal_for_user_turn(cleaned, session_id=session_id, owner_id=owner_id)
            b_state = br_mgr.get_state(session_id=session_id, owner_id=owner_id)
            if b_state is not None:
                b_status = str(getattr(b_state.status, "value", b_state.status)).lower()
                active_browser = b_status in (
                    "executing",
                    "waiting_for_user",
                    "waiting_confirmation",
                    "paused",
                    "blocked",
                )
            browser_brief = br_mgr.format_context_brief(
                session_id=session_id,
                owner_id=owner_id,
            )
            if browser_brief:
                memory_brief += f"\n\n{browser_brief}"
        except Exception as br_exc:
            logger.debug("Failed attaching browser context to memory brief: %s", br_exc)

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
                self._record_assistant_turn(
                    session_id,
                    reply,
                    owner_id=owner_id,
                    client_message_id=client_message_id,
                )
                self._task_mgr.mark_failed(task_rec.task_id, reply)
                return reply

            target_app = "Notepad"
            if "word" in lower_cleaned:
                target_app = "Word"

            goal_desc = f"Open {target_app} and type: {extracted_text}"
            logger.info("[IMAGE_TEXT_TASK] Delegating to AgentOrchestrator with exact extracted text (%d chars)", len(extracted_text))
            broadcast_agent_state_sync("EXECUTING", {"app": target_app})

            goal_kwargs: dict[str, Any] = {"confirmed": True, "session_id": session_id}
            if auth_context is not None:
                goal_kwargs["auth_context"] = auth_context
            if language is not None:
                goal_kwargs["language"] = language
            voice_reply, goal, plan = self._agent_orchestrator.process_goal_request(
                goal_desc, **goal_kwargs
            )

            # Clear camera frame from RAM after task completion to prevent leaks into later requests
            exec_ctx.clear_camera_frame()

            tools_used = [s.tool_name for s in plan.steps] if (plan and plan.steps) else []
            if tools_used:
                self._set_tools_executed(session_id, tools_used)

            broadcast_agent_state_sync("SPEAKING")
            self._record_assistant_turn(
                session_id,
                voice_reply,
                owner_id=owner_id,
                client_message_id=client_message_id,
                tools_used=tools_used,
            )
            if str(getattr(goal, "status", "")).upper().endswith("FAILED"):
                self._task_mgr.mark_failed(task_rec.task_id, voice_reply)
            else:
                self._task_mgr.mark_completed(task_rec.task_id, result=voice_reply)
            return voice_reply

        # --- 4. AI Provider Generation with Tool Declarations ---
        try:
            from backend.api.routes.stream import broadcast_agent_state_sync
            broadcast_agent_state_sync("THINKING")
        except Exception:
            pass

        turn_route = self._route_turn(
            effective_request,
            session_id=session_id,
            active_browser=active_browser,
            resumed_task=resumed_task,
            recent_history=recent_history,
            memory_brief=memory_brief,
            sec_mgr=sec_mgr,
            owner_id=owner_id,
        )

        # Clarify missing user preferences before invoking tools or inventing assumptions
        # (unless an active camera observation already resolves vague 'search it on Amazon')
        if turn_route.needs_clarification and not (
            cam_desc and self._is_ambiguous_amazon_search(cleaned)
        ):
            question = (turn_route.clarification_prompt or "Could you share a few more details before I proceed?").strip()
            if turn_route.transactional_context is not None:
                self._sync_transactional_context(
                    session_id,
                    owner_id,
                    task_rec,
                    turn_route.transactional_context,
                )
            self._task_mgr.mark_waiting_for_input(task_rec.task_id, question)
            self._set_tools_executed(session_id, [])
            self._record_assistant_turn(
                session_id,
                question,
                owner_id=owner_id,
                client_message_id=client_message_id,
                clarification_pending=True,
            )
            return question

        if turn_route.transactional_context is not None and turn_route.transactional_context.workflow_type != "none":
            self._sync_transactional_context(
                session_id,
                owner_id,
                task_rec,
                turn_route.transactional_context,
            )
        elif not active_browser:
            self._clear_unrelated_transactional_context(session_id, cleaned)

        tool_declarations = self._get_tool_declarations_for_provider(
            classification=turn_route,
            blackout_active=bool(getattr(sec_mgr, "is_blackout", False)),
        )
        response_text: str | None = None
        function_calls: list[dict[str, Any]] = []
        generation_exc: Exception | None = None

        try:
            ai_res = self._provider.generate_reply(
                effective_request,
                history=recent_history,
                memory_brief=memory_brief,
                tools=tool_declarations if tool_declarations else None,
                **self._build_routing_kwargs(
                    profile=turn_route.selected_profile,
                    task_category=turn_route.task_category,
                    tools_required=turn_route.tools_required,
                ),
            )
            if isinstance(ai_res, tuple):
                response_text, function_calls = ai_res
            else:
                response_text, function_calls = ai_res, []
        except AIProviderError as exc:
            sanitized_err = self._sanitize_text_safely(str(exc), sec_mgr=sec_mgr)
            try:
                exc.args = (sanitized_err,)
                generation_exc = exc
            except Exception:
                generation_exc = type(exc)(sanitized_err)
            logger.warning("AI reply generation failed, attempting rule-based agent orchestrator: %s", sanitized_err)

        # Recover or suppress raw JSON tool-call text if the model emitted JSON instead of native function calls
        if not function_calls and isinstance(response_text, str) and response_text.strip():
            parsed_calls, is_malformed_json = self._recover_text_tool_calls(response_text, tool_declarations)
            if parsed_calls:
                function_calls = parsed_calls
                response_text = None
            elif is_malformed_json:
                response_text = None
                try:
                    retry_prompt = (
                        f"{effective_request}\n\n"
                        "[System note: Your previous draft contained raw JSON instead of a tool call. "
                        "Invoke the required tool via native function calling now, or reply in plain natural language without JSON.]"
                    )
                    retry_res = self._provider.generate_reply(
                        retry_prompt,
                        history=recent_history,
                        memory_brief=memory_brief,
                        tools=tool_declarations if tool_declarations else None,
                        **self._build_routing_kwargs(
                            profile=turn_route.selected_profile,
                            task_category=turn_route.task_category,
                            tools_required=turn_route.tools_required,
                        ),
                    )
                    r_txt, r_calls = retry_res if isinstance(retry_res, tuple) else (retry_res, [])
                    if r_calls:
                        function_calls = r_calls
                        response_text = r_txt
                    elif isinstance(r_txt, str) and r_txt.strip():
                        p2, bad2 = self._recover_text_tool_calls(r_txt, tool_declarations)
                        if p2:
                            function_calls = p2
                            response_text = None
                        elif not bad2:
                            response_text = r_txt
                except Exception as retry_exc:
                    logger.debug("Malformed tool-JSON retry failed cleanly: %s", retry_exc)

        # Fallback to AgentOrchestrator if AI provider failed or produced nothing
        if not function_calls and not response_text:
            try:
                fb_kwargs: dict[str, Any] = {
                    "confirmed": confirmed,
                    "context_brief": memory_brief,
                    "session_id": session_id,
                }
                if auth_context is not None:
                    fb_kwargs["auth_context"] = auth_context
                if language is not None:
                    fb_kwargs["language"] = language
                voice_reply, goal, plan = self._agent_orchestrator.process_goal_request(
                    effective_request, **fb_kwargs
                )
                if plan and plan.steps:
                    tools_used = [s.tool_name for s in plan.steps]
                    self._set_tools_executed(session_id, tools_used)
                    self._record_assistant_turn(
                        session_id,
                        voice_reply,
                        owner_id=owner_id,
                        client_message_id=client_message_id,
                        tools_used=tools_used,
                    )
                    if getattr(goal, "status", None) == "FAILED":
                        self._task_mgr.mark_failed(task_rec.task_id, voice_reply)
                    else:
                        self._task_mgr.mark_completed(task_rec.task_id, result=voice_reply)
                    return voice_reply
            except Exception as plan_exc:
                logger.debug("Agent orchestrator fallback plan failed: %s", plan_exc)
            self._task_mgr.mark_failed(task_rec.task_id, str(generation_exc or "No reply generated"))
            if generation_exc:
                raise generation_exc
            raise AIProviderError("Could not generate a reply or execute a fallback plan.")

        # Emit acknowledgment immediately when provider returned an opening note alongside tool calls
        if function_calls and isinstance(response_text, str) and response_text.strip():
            self._emit_acknowledgment(on_acknowledgment, response_text.strip(), task_rec.task_id)

        # If provider returned text without tool calls, inspect whether it merely acknowledged the task
        if not function_calls and isinstance(response_text, str) and response_text.strip():
            eval_res = self._evaluate_turn_continuation(
                user_request=effective_request,
                assistant_reply=response_text.strip(),
            )
            if eval_res.turn_status == "NEEDS_USER_INPUT":
                question = (eval_res.clarification_question or response_text).strip()
                self._task_mgr.mark_waiting_for_input(task_rec.task_id, question)
                self._set_tools_executed(session_id, [])
                self._record_assistant_turn(
                    session_id,
                    question,
                    owner_id=owner_id,
                    client_message_id=client_message_id,
                    clarification_pending=True,
                )
                return question
            if eval_res.turn_status == "NEEDS_CONTINUATION":
                ack_text = (eval_res.acknowledgment_text or response_text).strip()
                self._emit_acknowledgment(on_acknowledgment, ack_text, task_rec.task_id)
                if self._task_mgr.is_cancelled(task_rec.task_id):
                    interrupted = "Task was interrupted before execution completed."
                    self._record_assistant_turn(
                        session_id,
                        interrupted,
                        owner_id=owner_id,
                        client_message_id=client_message_id,
                    )
                    return interrupted
                if not tool_declarations:
                    tool_declarations = self._get_tool_declarations_for_provider(force_all=True)
                cont_text, cont_calls, agent_reply = self._continue_after_acknowledgment(
                    user_request=effective_request,
                    acknowledgment_text=ack_text,
                    history=recent_history,
                    memory_brief=memory_brief,
                    tool_declarations=tool_declarations,
                    confirmed=confirmed,
                    language=language,
                    task_id=task_rec.task_id,
                    session_id=session_id,
                    auth_context=auth_context,
                    owner_id=owner_id,
                    client_message_id=client_message_id,
                )
                if agent_reply is not None:
                    return agent_reply
                response_text, function_calls = cont_text, cont_calls

        # --- 5. Iterative Multi-Step Tool Execution Loop ---
        final_reply = self._execute_tool_loop(
            task_rec=task_rec,
            user_request=effective_request,
            initial_text=response_text,
            initial_function_calls=function_calls,
            recent_history=recent_history,
            memory_brief=memory_brief,
            tool_declarations=tool_declarations,
            confirmed=confirmed,
            language=language,
            session_id=session_id,
            auth_context=auth_context,
            on_acknowledgment=on_acknowledgment,
            owner_id=owner_id,
            client_message_id=client_message_id,
        )
        return final_reply

    def handle_stream(
        self,
        message: str,
        history: list[dict[str, str]] | None = None,
        *,
        session_id: str | None = None,
        language: str | None = None,
        fast_path: bool = False,
        auth_context: Any | None = None,
        client_message_id: str | None = None,
    ):
        """Process turn and stream Gemini sentence chunks as they generate."""
        cleaned = (message or "").strip()
        if not cleaned:
            raise AIProviderError("Message cannot be empty.")

        from backend.security.manager import get_security_manager
        from backend.security.types import PrivacyBlackoutError
        sec_mgr = get_security_manager()
        if sec_mgr.is_blackout:
            logger.warning("[ORCH STREAM] Turn rejected: Central Security is in BLACKOUT mode.")
            raise PrivacyBlackoutError("Cloud AI queries are blocked in BLACKOUT mode.")

        # Strict Central Sanitization (never silently swallow failures)
        cleaned = self._sanitize_text_safely(cleaned, sec_mgr=sec_mgr)

        sid, owner_id = self._resolve_session_and_owner(session_id, auth_context)
        lock = self._session_mgr.get_session_lock(sid) if hasattr(self._session_mgr, "get_session_lock") else nullcontext()

        with ExecutionContext.bind_session(sid):
            with lock:
                if client_message_id and hasattr(self._session_mgr, "check_duplicate_reply"):
                    dup = self._session_mgr.check_duplicate_reply(sid, client_message_id)
                    if dup is not None:
                        self._set_tools_executed(session_id=sid, tools=list(dup.get("tools_used") or []))
                        dup_reply = str(dup["reply"])
                        dup = None
                        yield dup_reply
                        return

                self._set_tools_executed(sid, [])

                pending_reply, pending_handled = self._resolve_pending_confirmation_turn(
                    session_id=sid,
                    owner_id=owner_id,
                    cleaned=cleaned,
                    auth_context=auth_context,
                    client_message_id=client_message_id,
                )
                if pending_handled:
                    self._persist_session_context(sid, owner_id)
                    yield str(pending_reply or "")
                    return

                resumed_task, effective_request, wait_reply = self._resolve_waiting_clarification_turn(
                    session_id=sid,
                    owner_id=owner_id,
                    cleaned=cleaned,
                    language=language,
                    client_message_id=client_message_id,
                )
                if wait_reply is not None:
                    self._persist_session_context(sid, owner_id)
                    yield wait_reply
                    return

                # --- 1. Deterministic Fast Path (< 1ms execution) ---
                if fast_path and resumed_task is None:
                    fast_res = self._fast_path.evaluate(cleaned, language=language, auth_context=auth_context)
                    if fast_res.matched:
                        logger.info("[ORCH STREAM] Turn served via Fast Path: tool=%s", fast_res.tool_name)
                        tools_used = [fast_res.tool_name] if fast_res.tool_name else []
                        self._set_tools_executed(sid, tools_used)
                        self._record_user_turn(sid, cleaned, owner_id=owner_id, client_message_id=client_message_id)
                        self._record_assistant_turn(
                            sid,
                            fast_res.spoken_reply,
                            owner_id=owner_id,
                            client_message_id=client_message_id,
                            tools_used=tools_used,
                        )
                        self._persist_session_context(sid, owner_id)
                        fast_reply = fast_res.spoken_reply
                    else:
                        fast_reply = None
                else:
                    fast_reply = None

            if fast_reply is not None:
                yield fast_reply
                return

            # --- 2. Memory classification & conflict resolution (Dispatched to background) ---
            mem_fut = self._async_process_memory(cleaned)
            if mem_fut:
                try:
                    mem_fut.result(timeout=0.01)
                except Exception:
                    pass

            with lock:
                # --- 3. Record User Turn in SessionManager ---
                try:
                    if history and not self._session_mgr.get_history(sid):
                        for turn in history:
                            r = turn.get("role", "user")
                            c = turn.get("content", "")
                            if c:
                                self._session_mgr.add_message(r, c, session_id=sid)
                    self._record_user_turn(sid, cleaned, owner_id=owner_id, client_message_id=client_message_id)
                except Exception as exc:
                    logger.exception("SessionManager failed to add user message: %s", exc)

                try:
                    recent_history = self._session_mgr.get_recent_history(limit=8, session_id=sid)
                    if recent_history and recent_history[-1].get("content") == cleaned:
                        recent_history = recent_history[:-1]
                except Exception:
                    recent_history = (history or [])[-8:]

                try:
                    context_data = self._context_mgr.retrieve_context(cleaned)
                    retrieved_memories = context_data.get("memories", [])
                except Exception:
                    retrieved_memories = []

                profile = self._profiles.get()
                memory_brief = _format_context_brief(profile, retrieved_memories)

                # Attach authoritative per-utterance language policy (Roman Telugu default for Telugu)
                memory_brief += "\n\n" + build_turn_language_directive(cleaned, language)

                browser_brief = ""
                active_browser = False
                try:
                    from backend.browser.session_manager import get_browser_session_manager
                    br_mgr = get_browser_session_manager()
                    br_mgr.update_goal_for_user_turn(cleaned, session_id=sid, owner_id=owner_id)
                    b_state = br_mgr.get_state(session_id=sid, owner_id=owner_id)
                    if b_state is not None:
                        b_status = str(getattr(b_state.status, "value", b_state.status)).lower()
                        active_browser = b_status in (
                            "executing",
                            "waiting_for_user",
                            "waiting_confirmation",
                            "paused",
                            "blocked",
                        )
                    browser_brief = br_mgr.format_context_brief(
                        session_id=sid,
                        owner_id=owner_id,
                    )
                    if browser_brief:
                        memory_brief += f"\n\n{browser_brief}"
                except Exception as br_exc:
                    logger.debug("Failed attaching browser context to stream memory brief: %s", br_exc)

                task_rec = resumed_task or self._task_mgr.start_task(sid, cleaned, owner_id=owner_id)
                self._task_mgr.mark_running(task_rec.task_id)

            stream_route = self._route_turn(
                effective_request,
                session_id=sid,
                active_browser=active_browser,
                resumed_task=resumed_task,
                recent_history=recent_history,
                memory_brief=memory_brief,
                sec_mgr=sec_mgr,
                owner_id=owner_id,
            )
            if stream_route.needs_clarification:
                question = (stream_route.clarification_prompt or "Could you share a few more details before I proceed?").strip()
                with lock:
                    if stream_route.transactional_context is not None:
                        self._sync_transactional_context(
                            sid,
                            owner_id,
                            task_rec,
                            stream_route.transactional_context,
                        )
                    self._task_mgr.mark_waiting_for_input(task_rec.task_id, question)
                    try:
                        self._record_assistant_turn(
                            sid,
                            question,
                            owner_id=owner_id,
                            client_message_id=client_message_id,
                            clarification_pending=True,
                        )
                    except Exception as exc:
                        logger.exception("SessionManager failed to add stream clarification: %s", exc)
                    self._persist_session_context(sid, owner_id)
                yield question
                return

            if stream_route.transactional_context is not None and stream_route.transactional_context.workflow_type != "none":
                with lock:
                    self._sync_transactional_context(
                        sid,
                        owner_id,
                        task_rec,
                        stream_route.transactional_context,
                    )
            elif not active_browser:
                with lock:
                    self._clear_unrelated_transactional_context(sid, cleaned)

            full_reply_parts: list[str] = []
            for text_chunk in self._provider.generate_reply_stream(
                effective_request,
                history=recent_history,
                memory_brief=memory_brief,
                **self._build_routing_kwargs(
                    profile=stream_route.selected_profile,
                    task_category=stream_route.task_category,
                ),
            ):
                full_reply_parts.append(text_chunk)
                yield text_chunk

            full_text = " ".join(full_reply_parts).strip()
            post_yield_text: str | None = None
            with lock:
                if full_text:
                    eval_res = self._evaluate_turn_continuation(
                        user_request=effective_request,
                        assistant_reply=full_text,
                    )
                    if eval_res.turn_status == "NEEDS_USER_INPUT":
                        question = (eval_res.clarification_question or full_text).strip()
                        self._task_mgr.mark_waiting_for_input(task_rec.task_id, question)
                        try:
                            self._record_assistant_turn(
                                sid,
                                question,
                                owner_id=owner_id,
                                client_message_id=client_message_id,
                                clarification_pending=True,
                            )
                        except Exception as exc:
                            logger.exception("SessionManager failed to add assistant question: %s", exc)
                        self._persist_session_context(sid, owner_id)
                        return
                    if eval_res.turn_status == "NEEDS_CONTINUATION":
                        has_scoped_domains = bool(getattr(stream_route, "relevant_tool_domains", ()))
                        tool_declarations = self._get_tool_declarations_for_provider(
                            classification=stream_route if has_scoped_domains else None,
                            force_all=not has_scoped_domains,
                            blackout_active=bool(getattr(sec_mgr, "is_blackout", False)),
                        )
                        self._task_mgr.mark_running(task_rec.task_id, acknowledgment=full_text)
                        cont_text, cont_calls, agent_reply = self._continue_after_acknowledgment(
                            user_request=effective_request,
                            acknowledgment_text=full_text,
                            history=recent_history,
                            memory_brief=memory_brief,
                            tool_declarations=tool_declarations,
                            confirmed=False,
                            language=language,
                            task_id=task_rec.task_id,
                            session_id=sid,
                            auth_context=auth_context,
                            owner_id=owner_id,
                            client_message_id=client_message_id,
                        )
                        if agent_reply is not None:
                            self._persist_session_context(sid, owner_id)
                            post_yield_text = f"\n{agent_reply}"
                        else:
                            continued_reply = self._execute_tool_loop(
                                task_rec=task_rec,
                                user_request=effective_request,
                                initial_text=cont_text,
                                initial_function_calls=cont_calls,
                                recent_history=recent_history,
                                memory_brief=memory_brief,
                                tool_declarations=tool_declarations,
                                confirmed=False,
                                language=language,
                                session_id=sid,
                                auth_context=auth_context,
                                on_acknowledgment=None,
                                owner_id=owner_id,
                                client_message_id=client_message_id,
                            )
                            self._persist_session_context(sid, owner_id)
                            if continued_reply and continued_reply.strip() != full_text:
                                post_yield_text = f"\n{continued_reply}"

                if post_yield_text is None and (
                    not full_text or eval_res.turn_status not in ("NEEDS_USER_INPUT", "NEEDS_CONTINUATION")
                ):
                    self._task_mgr.mark_completed(task_rec.task_id, result=full_text)
                    try:
                        self._record_assistant_turn(
                            sid,
                            full_text,
                            owner_id=owner_id,
                            client_message_id=client_message_id,
                        )
                    except Exception as exc:
                        logger.exception("SessionManager failed to add assistant streaming response: %s", exc)
                    self._persist_session_context(sid, owner_id)

            if post_yield_text is not None:
                yield post_yield_text

    @property
    def task_state_manager(self) -> TaskStateManager:
        """Expose the TaskStateManager tracking conversation task execution."""
        return self._task_mgr

    def get_task_state(self, session_id: str | None = None) -> TaskState:
        """Return the current TaskState for ``session_id``."""
        return self._task_mgr.get_state(session_id)

    def cancel_active_task(self, session_id: str | None = None) -> bool:
        """Interrupt any running or waiting task cleanly."""
        try:
            from backend.browser.session_manager import get_browser_session_manager
            sid = (session_id or "").strip() or "default"
            get_browser_session_manager().mark_cancelled(session_id=sid)
        except Exception:
            pass
        return self._task_mgr.cancel_active_task(session_id)

    def _sanitize_text_safely(self, text: str, *, sec_mgr: Any | None = None) -> str:
        """Sanitize text strictly via SecurityManager/SecretSanitizer without silently bypassing errors."""
        if not text:
            return text
        from backend.security.sanitizer import SecretSanitizer

        mgr = sec_mgr
        if mgr is None:
            from backend.security.manager import get_security_manager
            mgr = get_security_manager()
        try:
            return mgr.sanitizer.sanitize_text(text)
        except Exception as exc:
            logger.warning("Primary sanitizer raised an error (%s); applying SecretSanitizer fallback.", exc)
            return SecretSanitizer.sanitize_text(text)

    def _build_routing_kwargs(
        self,
        *,
        profile: ModelProfileName | None = None,
        task_category: str | None = None,
        tools_required: bool | None = None,
    ) -> dict[str, Any]:
        """Pass routing metadata only when the active provider supports model routing."""
        return build_routing_kwargs(
            self._provider,
            profile=profile,
            task_category=task_category,
            tools_required=tools_required,
        )

    @property
    def last_intent_route(self) -> IntentRoute | None:
        """Return the most recent structured IntentRoute across sessions."""
        return self._last_intent_route

    def get_last_intent_route(self, session_id: str | None = None) -> IntentRoute | None:
        """Return the most recent structured IntentRoute for ``session_id``."""
        sid = (session_id or "").strip() or "default"
        return self._routes_by_session.get(sid)

    def _sync_transactional_context(
        self,
        session_id: str,
        owner_id: str,
        task_rec: TaskExecutionRecord | None,
        tx_ctx: TransactionalContext,
    ) -> None:
        """Persist structured transactional preference provenance across task, execution, and browser contexts."""
        if task_rec is not None and not tx_ctx.unresolved_task_id:
            tx_ctx = tx_ctx.model_copy(update={"unresolved_task_id": task_rec.task_id})
        payload = tx_ctx.model_dump()
        self._transactional_by_session[session_id] = payload
        if task_rec is not None:
            self._task_mgr.set_transactional_context(task_rec.task_id, payload)
        exec_ctx = ExecutionContext.for_session(session_id)
        exec_ctx.set_metadata("transactional_context", payload)
        try:
            from backend.browser.session_manager import get_browser_session_manager

            b_mgr = get_browser_session_manager()
            entry = b_mgr.get_entry(session_id=session_id, owner_id=owner_id)
            if entry is not None:
                with entry.lock:
                    entry.state.domain_context["transactional_context"] = payload
                    if tx_ctx.has_sufficient_details:
                        if tx_ctx.workflow_type == "food_ordering":
                            dish_slot = tx_ctx.slots.get("dish")
                            if dish_slot and dish_slot.confirmed and dish_slot.value:
                                if dish_slot.value not in entry.state.requested_items:
                                    entry.state.requested_items = [dish_slot.value]
                            rest_slot = tx_ctx.slots.get("restaurant")
                            if rest_slot and rest_slot.confirmed and rest_slot.value:
                                entry.state.restaurant_context = rest_slot.value
                        elif tx_ctx.workflow_type == "ecommerce_shopping":
                            prod_slot = tx_ctx.slots.get("product")
                            if prod_slot and prod_slot.confirmed and prod_slot.value:
                                if prod_slot.value not in entry.state.requested_items:
                                    entry.state.requested_items = [prod_slot.value]
                            plat_slot = tx_ctx.slots.get("platform")
                            if plat_slot and plat_slot.confirmed and plat_slot.value:
                                entry.state.restaurant_context = plat_slot.value
                        elif tx_ctx.workflow_type == "restaurant_booking":
                            rest_slot = tx_ctx.slots.get("restaurant")
                            if rest_slot and rest_slot.confirmed and rest_slot.value:
                                entry.state.restaurant_context = rest_slot.value
                    entry.state.touch()
                    b_mgr._save_entry_locked(entry)
        except Exception:
            pass

    def _get_active_transactional_context(
        self,
        session_id: str,
        *,
        owner_id: str = "local",
        task_rec: TaskExecutionRecord | None = None,
    ) -> dict[str, Any] | None:
        if task_rec is not None and getattr(task_rec, "transactional_context", None):
            return dict(task_rec.transactional_context)
        cached = self._transactional_by_session.get(session_id)
        if isinstance(cached, dict) and cached:
            return dict(cached)
        meta_tx = ExecutionContext.for_session(session_id).get_metadata("transactional_context")
        if isinstance(meta_tx, dict) and meta_tx:
            return dict(meta_tx)
        try:
            from backend.browser.session_manager import get_browser_session_manager

            b_state = get_browser_session_manager().get_state(session_id=session_id, owner_id=owner_id)
            if b_state is not None:
                b_tx = b_state.domain_context.get("transactional_context")
                if isinstance(b_tx, dict) and b_tx:
                    return dict(b_tx)
        except Exception:
            pass
        return None

    def _clear_unrelated_transactional_context(self, session_id: str, cleaned: str) -> None:
        from backend.ai.routing import _BROWSER_CONTEXT_REF_RE, _FOLLOWUP_CUE_RE

        if is_retry_or_continue_cue(cleaned) or _FOLLOWUP_CUE_RE.search(cleaned) or _BROWSER_CONTEXT_REF_RE.search(cleaned):
            return
        self._transactional_by_session.pop(session_id, None)
        ExecutionContext.for_session(session_id).set_metadata("transactional_context", None)

    def _route_turn(
        self,
        effective_request: str,
        *,
        session_id: str,
        active_browser: bool,
        resumed_task: TaskExecutionRecord | None,
        recent_history: list[dict[str, str]] | None,
        memory_brief: str,
        sec_mgr: Any | None,
        owner_id: str = "local",
    ) -> IntentRoute:
        """Classify turn via centralized IntentRouter while preserving active continuity safely."""
        fmt = getattr(self._provider, "tool_schema_format", "gemini")
        schema_format = "openai" if (isinstance(fmt, str) and fmt.strip().lower() == "openai") else "gemini"
        sec_blackout = bool(getattr(sec_mgr, "is_blackout", False))

        prior_route = self._routes_by_session.get(session_id)
        active_task_domains: tuple[str, ...] = ()
        if resumed_task is not None and prior_route is not None:
            active_task_domains = prior_route.relevant_tool_domains

        active_tx = self._get_active_transactional_context(
            session_id,
            owner_id=owner_id,
            task_rec=resumed_task,
        )
        # Never carry stale food/product slots into a brand-new generic request unless resuming/following up
        if resumed_task is None and active_tx is not None:
            from backend.ai.routing import _BROWSER_CONTEXT_REF_RE, _FOLLOWUP_CUE_RE, _GENERIC_FOOD_ORDER_RE
            is_followup_msg = (
                is_retry_or_continue_cue(effective_request)
                or bool(_FOLLOWUP_CUE_RE.search(effective_request))
                or bool(_BROWSER_CONTEXT_REF_RE.search(effective_request))
            )
            if _GENERIC_FOOD_ORDER_RE.search(effective_request) or not is_followup_msg:
                active_tx = None

        route = IntentRouter.route(
            effective_request,
            operation="reply",
            has_browser_activity=active_browser,
            resumed_task=(resumed_task is not None),
            active_task_domains=active_task_domains,
            active_transactional_context=active_tx,
            history=recent_history,
            context_brief=memory_brief,
            security_blackout=sec_blackout,
            registry=self._tool_registry,
            schema_format=schema_format,
        )
        route = IntentRouter.disambiguate_with_provider(
            route,
            text=effective_request,
            provider=self._provider,
        )
        self._last_intent_route = route
        self._routes_by_session[session_id] = route
        return route

    def _get_tool_declarations_for_provider(
        self,
        *,
        classification: IntentRoute | TaskClassification | None = None,
        force_all: bool = False,
        blackout_active: bool = False,
    ) -> list[dict[str, Any]]:
        """Resolve tool declarations matching the active provider schema (scoped when routed)."""
        supports_tools = getattr(self._provider, "supports_tools", True)
        if supports_tools is False:
            return []
        fmt = getattr(self._provider, "tool_schema_format", "gemini")
        schema_format = "openai" if (isinstance(fmt, str) and fmt.strip().lower() == "openai") else "gemini"
        if classification is not None and not force_all:
            return select_tool_declarations(
                self._tool_registry,
                classification,
                schema_format=schema_format,
                blackout_active=blackout_active,
            )
        if schema_format == "openai":
            return self._tool_registry.get_openai_declarations()
        return self._tool_registry.get_gemini_declarations()

    def _emit_acknowledgment(
        self,
        on_acknowledgment: Any | None,
        text: str,
        task_id: str,
    ) -> None:
        cleaned_ack = (text or "").strip()
        if not cleaned_ack:
            return
        self._task_mgr.mark_running(task_id, acknowledgment=cleaned_ack)
        try:
            from backend.api.routes.stream import broadcast_agent_state_sync
            broadcast_agent_state_sync("EXECUTING", {"acknowledgment": cleaned_ack})
        except Exception:
            pass
        if callable(on_acknowledgment):
            try:
                on_acknowledgment(cleaned_ack)
            except Exception as exc:
                logger.debug("on_acknowledgment callback failed safely: %s", exc)

    @staticmethod
    def _looks_like_malformed_tool_json(text: str | None) -> bool:
        from backend.ai.providers.cloud_gemini import looks_like_text_tool_call

        return looks_like_text_tool_call(text)

    def _recover_text_tool_calls(
        self,
        text: str | None,
        tool_declarations: list[dict[str, Any]] | None,
    ) -> tuple[list[dict[str, Any]], bool]:
        from backend.ai.providers.cloud_gemini import (
            _collect_declared_tool_names,
            parse_text_tool_calls,
        )

        allowed = _collect_declared_tool_names(tool_declarations)
        if not allowed and getattr(self, "_tool_registry", None) is not None:
            allowed = {s.name for s in self._tool_registry.list_schemas()}
        return parse_text_tool_calls(text, allowed if allowed else None)

    @staticmethod
    def _is_visual_camera_question(text: str) -> bool:
        """Detect turns asking Hey Luck to look through the integrated camera right now."""
        lower = (text or "").strip().lower()
        if not lower:
            return False
        # Normalize common STT mishearings ("in hand" -> "in and" / "in end")
        normalized = (
            lower.replace(" in my and", " in my hand")
            .replace(" in and ", " in hand ")
            .replace(" product in and", " product in hand")
            .replace(" item in and", " item in hand")
            .replace(" in my end", " in my hand")
            .replace(" product in end", " product in hand")
        )
        patterns = (
            "can you see me",
            "do you see me",
            "see me",
            "what am i holding",
            "what's in my hand",
            "what is in my hand",
            "in my hand",
            "in hand",
            "product in hand",
            "product in my hand",
            "item in my hand",
            "this product",
            "search this",
            "buy this",
            "what am i showing",
            "what am i wearing",
            "what is this",
            "what's this",
            "whats this",
            "look at this",
            "look at me",
            "what do you see",
            "tell me what you see",
            "check my camera",
            "use the camera",
            "from my camera",
            "on camera",
            "దిస్ ప్రోడక్ట్",
            "ఈ ప్రోడక్ట్",
            "నా చేతిలో",
            "ఇది ఏమిటి",
            "నేను ఏమి పట్టుకున్నాను",
            "కనిపిస్తుందా",
            "यह क्या है",
            "मेरे हाथ में",
            "क्या दिख रहा है",
            "क्या देख सकते हो",
        )
        return any(p in normalized for p in patterns)

    @staticmethod
    def _is_generic_product_query(query: str) -> bool:
        """Return True for placeholder queries like 'product', 'item', 'it', or 'this product'."""
        import re as _re

        norm = _re.sub(r"\s+", " ", (query or "").strip().lower()).strip(" .!?,:;'\"")
        return norm in {
            "",
            "product", "products", "item", "items", "thing", "things",
            "this", "that", "it", "one", "something", "anything", "object", "stuff",
            "this product", "that product", "this item", "that item", "my product",
            "product in hand", "product in my hand", "product in and", "item in hand",
        }

    @staticmethod
    def _is_ambiguous_amazon_search(text: str) -> bool:
        """Detect vague Amazon search commands that omit an explicit product name."""
        import re as _re

        cleaned = _re.sub(r"\s+", " ", (text or "").strip().lower()).strip(" .!?,:;")
        if not cleaned or "amazon" not in cleaned:
            return False

        explicit_vague = (
            r"^(?:please\s+|can\s+you\s+|hey\s+luck[\s,]+)?(?:search|find|look\s*up|check|buy|order|get|open)"
            r"(?:\s+(?:for|up))?(?:\s+(?:it|this|that|this\s+one|that\s+one|something|anything))?"
            r"\s+(?:in|on|at|from)\s+amazon(?:\.in|\.com)?$"
        )
        bare_amazon = (
            r"^(?:please\s+|can\s+you\s+)?(?:open\s+amazon\s+and\s+)?search(?:\s+(?:for\s+)?(?:it|this|that))?"
            r"\s+(?:in|on|at)\s+amazon(?:\.in|\.com)?$"
        )
        search_amazon_only = r"^(?:please\s+)?search\s+amazon(?:\.in|\.com)?(?:\s+for\s+(?:it|this|that|something))?$"
        return bool(
            _re.match(explicit_vague, cleaned)
            or _re.match(bare_amazon, cleaned)
            or _re.match(search_amazon_only, cleaned)
        )

    @staticmethod
    def _has_resolved_product_context(
        recent_history: list[dict[str, str]] | None,
        camera_desc: str | None,
    ) -> bool:
        """True only when active camera observation or immediately preceding turn names a product."""
        if (camera_desc or "").strip():
            return True
        if not recent_history:
            return False
        # Inspect ONLY the immediately preceding turn pair (never older sessions)
        tail = recent_history[-2:]
        for turn in reversed(tail):
            content = (turn.get("content") or "").strip()
            low = content.lower()
            if not content:
                continue
            if "what would you like me to search for on amazon" in low:
                continue
            if ChatOrchestrator._is_ambiguous_amazon_search(content):
                continue
            if len(content) >= 4:
                return True
        return False

    @staticmethod
    def _is_amazon_search_tool_call(tool_name: str, args: dict[str, Any]) -> bool:
        n = str(tool_name or "").strip().lower()
        if n == "search_amazon":
            return True
        if n in ("browser_open", "open_website", "open_browser", "navigate_browser"):
            url_val = str(args.get("url") or "").lower()
            if "amazon." in url_val and ("/s?" in url_val or "k=" in url_val or "search" in url_val):
                return True
        return False

    @staticmethod
    def _is_affirmative_text(lower_msg: str) -> bool:
        affirmative_tokens = (
            "yes", "yeah", "yep", "sure", "proceed", "continue", "ok", "okay",
            "confirm", "do it", "go ahead", "start", "allow",
            # Telugu native + English transliterations heard by multilingual STT
            "అవును", "సరే", "చెయ్యి", "చేయి", "ముందుకు సాగండి", "ముందుకు", "హా", "హాం",
            "కంటిన్యూ", "ఓకే", "ఓకె", "ఎస్", "యస్", "ష్యూర్", "కన్ఫర్మ్", "ప్రొసీడ్", "స్టార్ట్", "అలో", "అనుమతించు",
            # Hindi native + English transliterations heard by multilingual STT
            "हाँ", "हां", "ठीक है", "ठीक", "शुरू करो", "आगे बढ़ो", "करो", "जारी रखो", "जारी",
            "कंटिन्यू", "ओके", "यस", "कन्फर्म", "प्रोसीड", "स्टार्ट", "अलाउ",
            # Tamil native + English transliterations
            "ஆமாம்", "சரி", "தொடரவும்", "கன்டினியூ", "ஓகே",
        )
        return any(
            tok == lower_msg
            or lower_msg.startswith(tok + " ")
            or f" {tok} " in f" {lower_msg} "
            for tok in affirmative_tokens
        )

    @staticmethod
    def _is_negative_text(lower_msg: str) -> bool:
        negative_tokens = (
            "no", "nope", "cancel", "stop", "dont", "don't", "deny",
            # Telugu native + English transliterations
            "వద్దు", "ఆపు", "రద్దు", "కాదు", "నో", "క్యాన్సిల్", "స్టాప్", "బంద్",
            # Hindi native + English transliterations
            "नहीं", "रोको", "रद्द करो", "रद्द", "मत करो", "नो", "कैंसल", "स्टॉप",
            # Tamil native + English transliterations
            "இல்லை", "வேண்டாம்", "நிறுத்து", "ரத்து",
        )
        return any(
            tok == lower_msg
            or lower_msg.startswith(tok + " ")
            or f" {tok} " in f" {lower_msg} "
            for tok in negative_tokens
        )

    @staticmethod
    def _clear_browser_waiting_confirmation(session_id: str, owner_id: str) -> None:
        try:
            from backend.browser.session_manager import get_browser_session_manager
            get_browser_session_manager().set_waiting_confirmation(
                None,
                session_id=session_id,
                owner_id=owner_id,
            )
        except Exception:
            pass

    def _check_pending_confirmation_validity(
        self,
        pending: dict[str, Any],
        *,
        session_id: str,
        owner_id: str,
        user_message: str,
    ) -> tuple[bool, str]:
        """Verify pending confirmation is neither expired nor mismatched against current/new goals."""
        expires_at = pending.get("expires_at")
        if isinstance(expires_at, (int, float)) and time.time() > float(expires_at):
            return False, "expired"

        bound_goal_id = str(pending.get("goal_id") or "").strip()
        active_rec = self._task_mgr.get_session_task(session_id)
        if bound_goal_id and active_rec and active_rec.task_id != bound_goal_id:
            return False, "superseded_task"

        tool_name = str(pending.get("tool_name") or "")
        target_item = str(pending.get("target_item") or "").strip()
        summary = str(pending.get("summary") or "").strip()
        goal_text = str(pending.get("goal_text") or "").strip()

        try:
            from backend.browser.session_manager import (
                extract_requested_items_from_text,
                get_browser_session_manager,
                items_match_request,
            )

            msg_items = extract_requested_items_from_text(user_message)
            if msg_items:
                ref_haystack = " ".join(p for p in (target_item, summary, goal_text) if p).strip()
                if ref_haystack and not any(items_match_request(it, ref_haystack) for it in msg_items):
                    return False, "user_changed_goal"

            if tool_name.startswith("browser_"):
                b_state = get_browser_session_manager().get_state(session_id=session_id, owner_id=owner_id)
                if b_state is not None:
                    bound_btask = str(pending.get("browser_task_id") or "").strip()
                    if bound_btask and b_state.task_id != bound_btask:
                        return False, "superseded_browser_task"
                    if b_state.requested_items:
                        ref_text = " ".join(p for p in (target_item, summary, goal_text) if p).strip()
                        if ref_text and not any(items_match_request(req, ref_text) for req in b_state.requested_items):
                            return False, "item_mismatch"
        except Exception:
            pass

        return True, ""

    def _resolve_pending_confirmation_turn(
        self,
        *,
        session_id: str,
        owner_id: str,
        cleaned: str,
        auth_context: Any | None,
        client_message_id: str | None,
    ) -> tuple[str | None, bool]:
        """Handle pending confirmation safely; reject/expire stale confirmations instead of executing."""
        pending = self._get_pending_confirmation(session_id, owner_id=owner_id)
        if not pending:
            return None, False

        lower_msg = cleaned.lower().strip(" .!?,:;")
        is_affirmative = self._is_affirmative_text(lower_msg)
        is_negative = self._is_negative_text(lower_msg)
        tool_name = str(pending.get("tool_name") or "")

        if is_affirmative:
            valid, invalid_reason = self._check_pending_confirmation_validity(
                pending,
                session_id=session_id,
                owner_id=owner_id,
                user_message=cleaned,
            )
            self._set_pending_confirmation(session_id, None, owner_id=owner_id)
            if not valid:
                if tool_name.startswith("browser_"):
                    self._clear_browser_waiting_confirmation(session_id, owner_id)
                self._task_mgr.cancel_active_task(
                    session_id,
                    reason=f"Pending confirmation invalidated ({invalid_reason}).",
                )
                if invalid_reason == "user_changed_goal":
                    # User changed goals (e.g. "proceed with Pav Bhaji") -> fall through cleanly to new goal!
                    return None, False

                old_label = (
                    pending.get("summary")
                    or pending.get("target_item")
                    or pending.get("goal_text")
                    or tool_name
                )
                reply = (
                    f"The previous confirmation for '{old_label}' is no longer active "
                    f"({invalid_reason.replace('_', ' ')}), so I did not execute it. "
                    "Please tell me explicitly which item or action you want me to handle next."
                )
                self._record_user_turn(session_id, cleaned, owner_id=owner_id, client_message_id=client_message_id)
                self._record_assistant_turn(
                    session_id,
                    reply,
                    owner_id=owner_id,
                    client_message_id=client_message_id,
                )
                return reply, True

            args = pending.get("arguments", {})
            if tool_name == "start_camera":
                try:
                    from backend.tools.tools.camera_tools import get_camera_service
                    get_camera_service().request_permission(granted_by="user_confirmation")
                except Exception:
                    pass

            from backend.tools.tool_schema import ToolRequest
            tool_req = ToolRequest(tool_name=tool_name, arguments=args)
            tool_res = self._tool_executor.execute(tool_req, confirmed=True, auth_context=auth_context)

            self._record_user_turn(session_id, cleaned, owner_id=owner_id, client_message_id=client_message_id)
            self._set_tools_executed(session_id, [tool_name])

            is_verified = bool(getattr(tool_res, "verified", False))
            if tool_res.success and is_verified:
                if tool_name == "start_camera":
                    reply = "Camera started successfully and is now ACTIVE."
                elif tool_name.startswith("browser_") and tool_res.result:
                    reply = self._sanitize_text_safely(str(tool_res.result))
                else:
                    reply = f"Action '{tool_name}' confirmed and completed successfully."
            elif tool_res.success and not is_verified:
                reply = (
                    f"Action '{tool_name}' ran, but the resulting state could not be verified: "
                    f"{self._sanitize_text_safely(str(tool_res.result or 'no observable change'))}"
                )
            else:
                reply = f"Action '{tool_name}' failed: {tool_res.error}"

            if tool_name.startswith("browser_"):
                try:
                    from backend.browser.session_manager import get_browser_session_manager
                    mgr = get_browser_session_manager()
                    if not (tool_res.success and is_verified):
                        mgr.set_waiting_confirmation(None, session_id=session_id, owner_id=owner_id)
                        mgr.record_step(
                            "",
                            session_id=session_id,
                            owner_id=owner_id,
                            error=str(tool_res.error or f"Unverified result from {tool_name}"),
                        )
                    elif tool_name != "browser_confirm_submit":
                        mgr.set_waiting_confirmation(None, session_id=session_id, owner_id=owner_id)
                except Exception:
                    pass

            self._record_assistant_turn(
                session_id,
                reply,
                owner_id=owner_id,
                client_message_id=client_message_id,
                tools_used=[tool_name],
            )
            active_rec = self._task_mgr.get_session_task(session_id)
            if active_rec and active_rec.state in (TaskState.PENDING, TaskState.RUNNING, TaskState.WAITING_FOR_INPUT):
                if tool_res.success and is_verified:
                    self._task_mgr.mark_completed(active_rec.task_id, result=reply)
                else:
                    self._task_mgr.mark_failed(active_rec.task_id, reply)
            return reply, True

        if is_negative:
            self._set_pending_confirmation(session_id, None, owner_id=owner_id)
            if tool_name.startswith("browser_"):
                self._clear_browser_waiting_confirmation(session_id, owner_id)
            reply = f"Action '{tool_name}' was cancelled."
            self._record_user_turn(session_id, cleaned, owner_id=owner_id, client_message_id=client_message_id)
            self._record_assistant_turn(
                session_id,
                reply,
                owner_id=owner_id,
                client_message_id=client_message_id,
            )
            active_rec = self._task_mgr.get_session_task(session_id)
            if active_rec and active_rec.state in (TaskState.PENDING, TaskState.RUNNING, TaskState.WAITING_FOR_INPUT):
                self._task_mgr.mark_failed(active_rec.task_id, reply)
            return reply, True

        # Non-confirmation new request: invalidate stale confirmation & supersede any waiting task!
        self._set_pending_confirmation(session_id, None, owner_id=owner_id)
        if tool_name.startswith("browser_"):
            self._clear_browser_waiting_confirmation(session_id, owner_id)
        self._task_mgr.cancel_active_task(
            session_id,
            reason=f"Pending confirmation superseded by new user request: {cleaned[:100]}",
        )
        return None, False

    def _resolve_waiting_clarification_turn(
        self,
        *,
        session_id: str,
        owner_id: str,
        cleaned: str,
        language: str | None,
        client_message_id: str | None,
    ) -> tuple[TaskExecutionRecord | None, str, str | None]:
        """Resolve WAITING_FOR_INPUT & retryable tasks safely without inventing preferences or hijacking unrelated chat."""
        retry_cue = is_retry_or_continue_cue(cleaned)
        resumed_task: TaskExecutionRecord | None = self._task_mgr.get_waiting_task(session_id)
        resumed_from_failed = False

        if resumed_task is None and retry_cue:
            candidate = self._task_mgr.get_retryable_task(session_id)
            if candidate is not None:
                resumed_task = candidate
                resumed_from_failed = candidate.state == TaskState.FAILED

        if resumed_task is None:
            return None, cleaned, None

        lower_follow = cleaned.lower().strip(" .!?,:;")
        if lower_follow in ("cancel", "stop", "abort", "never mind", "forget it"):
            self._task_mgr.cancel_active_task(session_id, reason="Cancelled by user.")
            self._transactional_by_session.pop(session_id, None)
            ExecutionContext.for_session(session_id).set_metadata("transactional_context", None)
            try:
                from backend.browser.session_manager import get_browser_session_manager
                get_browser_session_manager().mark_cancelled(
                    reason="Cancelled by user.",
                    session_id=session_id,
                    owner_id=owner_id,
                )
            except Exception:
                pass
            reply = format_policy_message("task_cancelled", user_message=cleaned, detected_language=language)
            self._record_user_turn(session_id, cleaned, owner_id=owner_id, client_message_id=client_message_id)
            self._record_assistant_turn(
                session_id,
                reply,
                owner_id=owner_id,
                client_message_id=client_message_id,
            )
            return None, cleaned, reply

        prior_tx_raw = self._get_active_transactional_context(
            session_id,
            owner_id=owner_id,
            task_rec=resumed_task,
        )

        # Build saved-memory suggestions brief cleanly if any preferences exist
        mem_brief_for_clar = ""
        try:
            ctx_data = self._context_mgr.retrieve_context(resumed_task.user_request or cleaned)
            mem_list = ctx_data.get("memories", [])
            if mem_list:
                mem_brief_for_clar = _format_context_brief(self._profiles.get(), mem_list)
        except Exception:
            mem_brief_for_clar = ""

        # If this is a retry/continue cue ("try again", "continue", "proceed", "do it now", "retry"):
        # NEVER bypass unresolved preference clarification!
        if retry_cue:
            tx_check, retry_clar_prompt = build_transactional_context(
                resumed_task.user_request,
                context_brief=mem_brief_for_clar,
                active_context=prior_tx_raw,
            )
            if tx_check.workflow_type != "none" and not tx_check.has_sufficient_details:
                question = (retry_clar_prompt or resumed_task.clarification_question or "What food or details would you like me to use?").strip()
                self._sync_transactional_context(session_id, owner_id, resumed_task, tx_check)
                if resumed_from_failed:
                    self._task_mgr.resume_task(resumed_task.task_id, allow_failed=True)
                self._task_mgr.mark_waiting_for_input(resumed_task.task_id, question)
                self._set_tools_executed(session_id, [])
                self._record_user_turn(session_id, cleaned, owner_id=owner_id, client_message_id=client_message_id)
                self._record_assistant_turn(
                    session_id,
                    question,
                    owner_id=owner_id,
                    client_message_id=client_message_id,
                    clarification_pending=True,
                )
                return None, cleaned, question

            resumed = self._task_mgr.resume_task(resumed_task.task_id, allow_failed=resumed_from_failed)
            if resumed is not None:
                resumed_task = resumed
                if tx_check.workflow_type != "none":
                    self._sync_transactional_context(session_id, owner_id, resumed_task, tx_check)
                eff_req = (
                    f"Original request: {resumed_task.user_request}\n"
                    f"User retry instruction: {cleaned}"
                )
                return resumed_task, eff_req, None
            return None, cleaned, None

        # Detect unrelated new conversation / task (e.g. "What is 2 + 2?", "Track my train", "Thanks!")
        # so it does NOT hijack or resume an old waiting transactional task.
        prior_suggestions = list((prior_tx_raw or {}).get("suggested_preferences") or [])
        is_yes_no_to_suggestion = bool(
            prior_suggestions
            and lower_follow in ("yes", "yeah", "yep", "sure", "ok", "okay", "that one", "same", "yes please", "sure thing")
        )
        if not is_yes_no_to_suggestion:
            cand_route = IntentRouter.route(cleaned)
            non_tx_domains = set(cand_route.relevant_tool_domains) - {"browser"}
            is_unrelated_intent = bool(
                non_tx_domains
                or cand_route.primary_intent
                in (
                    IntentCategory.INFORMATION_RETRIEVAL,
                    IntentCategory.CODING,
                    IntentCategory.VISION,
                    IntentCategory.DOCUMENT_PROCESSING,
                    IntentCategory.RESEARCH,
                    IntentCategory.COMPLEX_REASONING,
                )
                or (
                    cand_route.primary_intent == IntentCategory.CONVERSATION
                    and lower_follow in (
                        "hi", "hello", "hey", "thanks", "thank you", "ok", "okay",
                        "bye", "goodbye", "how are you", "who are you", "what is your name", "cool", "great",
                    )
                )
            )
            # Only treat CONVERSATION fallback as unrelated if it didn't supply a food/booking answer
            if is_unrelated_intent:
                self._task_mgr.cancel_active_task(
                    session_id,
                    reason=f"Waiting task parked/superseded by unrelated request: {cleaned[:100]}",
                )
                self._transactional_by_session.pop(session_id, None)
                ExecutionContext.for_session(session_id).set_metadata("transactional_context", None)
                return None, cleaned, None

        # Distinguish a superseding new goal (e.g. "Order Pav Bhaji" vs prior "Order Pizza")
        supersedes = False
        try:
            from backend.browser.session_manager import (
                extract_requested_items_from_text,
                items_match_request,
            )

            new_items = extract_requested_items_from_text(cleaned)
            prior_req = str(resumed_task.user_request or "")
            prior_items = extract_requested_items_from_text(prior_req)
            if prior_items and new_items and not any(items_match_request(it, prior_req) for it in new_items):
                supersedes = True
            elif any(
                lower_follow.startswith(pfx)
                for pfx in ("forget that", "new order", "switch to ", "change to ")
            ):
                supersedes = True
            elif any(lower_follow.startswith(pfx) for pfx in ("actually ", "instead ")) and (
                bool(prior_items) or bool(new_items)
            ):
                supersedes = True
        except Exception:
            pass

        if supersedes:
            self._task_mgr.cancel_active_task(
                session_id,
                reason=f"Superseded by new goal: {cleaned[:100]}",
            )
            self._transactional_by_session.pop(session_id, None)
            ExecutionContext.for_session(session_id).set_metadata("transactional_context", None)
            return None, cleaned, None

        # Merge progressive clarification onto active TransactionalContext if this is a transactional task
        tx_prior, _ = build_transactional_context(
            resumed_task.user_request,
            context_brief=mem_brief_for_clar,
            active_context=prior_tx_raw,
        )
        if tx_prior.workflow_type != "none":
            merged_tx, next_clar_prompt = merge_transactional_clarification(
                tx_prior,
                cleaned,
                context_brief=mem_brief_for_clar,
            )
            self._sync_transactional_context(session_id, owner_id, resumed_task, merged_tx)
            if not merged_tx.has_sufficient_details and next_clar_prompt:
                self._task_mgr.mark_waiting_for_input(resumed_task.task_id, next_clar_prompt)
                self._set_tools_executed(session_id, [])
                self._record_user_turn(session_id, cleaned, owner_id=owner_id, client_message_id=client_message_id)
                self._record_assistant_turn(
                    session_id,
                    next_clar_prompt,
                    owner_id=owner_id,
                    client_message_id=client_message_id,
                    clarification_pending=True,
                )
                return None, cleaned, next_clar_prompt

            resumed = self._task_mgr.resume_task(resumed_task.task_id)
            if resumed is not None:
                resumed_task = resumed
                confirmed_summary = ", ".join(
                    f"{k}={v.value}" for k, v in merged_tx.slots.items() if v.confirmed and v.value
                )
                q_ctx = f" (Asked: '{resumed_task.clarification_question}')" if resumed_task.clarification_question else ""
                eff_req = (
                    f"Original request: {resumed_task.user_request}{q_ctx}\n"
                    f"Confirmed preferences: {confirmed_summary}\n"
                    f"User clarification: {cleaned}"
                )
                return resumed_task, eff_req, None

        resumed = self._task_mgr.resume_task(resumed_task.task_id)
        if resumed is not None:
            resumed_task = resumed
            q_ctx = f" (Asked: '{resumed_task.clarification_question}')" if resumed_task.clarification_question else ""
            effective_request = (
                f"Original request: {resumed_task.user_request}{q_ctx}\n"
                f"User clarification: {cleaned}"
            )
            return resumed_task, effective_request, None
        return None, cleaned, None

    def _evaluate_turn_continuation(
        self,
        *,
        user_request: str,
        assistant_reply: str,
    ) -> TurnEvaluation:
        """Use provider-agnostic structured output to distinguish final answers vs bare promises."""
        if not hasattr(self._provider, "generate_structured"):
            return TurnEvaluation(turn_status="FINAL_ANSWER")

        eval_prompt = (
            "Determine whether the assistant's response completes the user's request or leaves work undone.\n"
            "Classify turn_status strictly as one of:\n"
            "- FINAL_ANSWER: Directly answers the question, greets/chats casually, or reports completed results.\n"
            "- NEEDS_CONTINUATION: Only acknowledges or promises future work (e.g., says it will look into it, check, search, research, or take a moment) without actually doing the task or giving the answer.\n"
            "- NEEDS_USER_INPUT: Explicitly asks the user a clarifying question or requests missing details required to proceed.\n\n"
            f"User request: {user_request}\n"
            f"Assistant response: {assistant_reply}\n"
        )
        try:
            raw_json = self._provider.generate_structured(
                eval_prompt,
                TurnEvaluation,
                **self._build_routing_kwargs(
                    profile=ModelProfileName.FAST_CHAT,
                    task_category="turn_evaluation",
                ),
            )
            if not isinstance(raw_json, str) or not raw_json.strip():
                return TurnEvaluation(turn_status="FINAL_ANSWER")
            return TurnEvaluation.model_validate_json(raw_json)
        except Exception as exc:
            logger.debug("Turn continuation classification fallback to FINAL_ANSWER: %s", exc)
            return TurnEvaluation(turn_status="FINAL_ANSWER")

    def _continue_after_acknowledgment(
        self,
        *,
        user_request: str,
        acknowledgment_text: str,
        history: list[dict[str, str]],
        memory_brief: str,
        tool_declarations: list[dict[str, Any]],
        confirmed: bool,
        language: str | None,
        task_id: str,
        session_id: str | None,
        auth_context: Any | None = None,
        owner_id: str = "local",
        client_message_id: str | None = None,
    ) -> tuple[str | None, list[dict[str, Any]], str | None]:
        """Automatically continue execution when the initial turn only emitted an acknowledgment."""
        lang_note = "\n" + build_turn_language_directive(user_request, language, concise_followup=True).strip()

        continuation_prompt = (
            f"Original user request: '{user_request}'.\n"
            f"You just acknowledged this request with: '{acknowledgment_text}'.\n"
            "Do NOT output another acknowledgment or promise. "
            "Execute the required tool(s) now, OR if no tool applies, deliver the complete direct answer immediately."
            f"{lang_note}"
        )

        cont_route = TaskRouter.classify(
            user_request,
            operation="reply",
            tools=tool_declarations or None,
            tools_required=bool(tool_declarations),
        )
        cont_text: str | None = None
        cont_calls: list[dict[str, Any]] = []
        try:
            res = self._provider.generate_reply(
                continuation_prompt,
                history=history,
                memory_brief=memory_brief,
                tools=tool_declarations if tool_declarations else None,
                **self._build_routing_kwargs(
                    profile=cont_route.profile,
                    task_category="continuation",
                    tools_required=bool(tool_declarations),
                ),
            )
            if isinstance(res, tuple):
                cont_text, cont_calls = res
            else:
                cont_text, cont_calls = res, []
        except AIProviderError as exc:
            logger.warning("Continuation generate_reply failed: %s", exc)

        if cont_calls:
            return cont_text, cont_calls, None

        # Check whether the continuation produced a real substantive reply or remained stuck
        if isinstance(cont_text, str) and cont_text.strip():
            re_eval = self._evaluate_turn_continuation(
                user_request=user_request,
                assistant_reply=cont_text.strip(),
            )
            if re_eval.turn_status == "NEEDS_USER_INPUT":
                question = (re_eval.clarification_question or cont_text).strip()
                self._task_mgr.mark_waiting_for_input(task_id, question)
                self._record_assistant_turn(
                    session_id or "default",
                    question,
                    owner_id=owner_id,
                    client_message_id=client_message_id,
                    clarification_pending=True,
                )
                return None, [], question
            if re_eval.turn_status != "NEEDS_CONTINUATION":
                return cont_text, [], None

        # Fallback to AgentOrchestrator planner/executor when provider still didn't act
        try:
            agent_kwargs: dict[str, Any] = {
                "confirmed": confirmed,
                "context_brief": memory_brief,
                "session_id": session_id,
            }
            if auth_context is not None:
                agent_kwargs["auth_context"] = auth_context
            if language is not None:
                agent_kwargs["language"] = language
            voice_reply, goal, plan = self._agent_orchestrator.process_goal_request(
                user_request, **agent_kwargs
            )
            if plan and plan.steps:
                tools_used = [s.tool_name for s in plan.steps]
                self._set_tools_executed(session_id or "default", tools_used)
                for step in plan.steps:
                    self._task_mgr.add_progress(task_id, f"Planned step: {step.tool_name}", tool_name=step.tool_name)
                self._record_assistant_turn(
                    session_id or "default",
                    voice_reply,
                    owner_id=owner_id,
                    client_message_id=client_message_id,
                    tools_used=tools_used,
                )
                if getattr(goal, "status", None) == "FAILED":
                    self._task_mgr.mark_failed(task_id, voice_reply)
                else:
                    self._task_mgr.mark_completed(task_id, result=voice_reply)
                return None, [], voice_reply
        except Exception as plan_exc:
            logger.warning("AgentOrchestrator continuation fallback failed: %s", plan_exc)

        if cont_text and cont_text.strip() and cont_text.strip() != acknowledgment_text:
            return cont_text, [], None

        failure_msg = format_policy_message(
            "ack_uncompleted",
            user_message=user_request,
            detected_language=language,
            req=user_request,
        )
        self._task_mgr.mark_failed(task_id, failure_msg)
        self._set_tools_executed(session_id or "default", [])
        self._record_assistant_turn(
            session_id or "default",
            failure_msg,
            owner_id=owner_id,
            client_message_id=client_message_id,
        )
        return None, [], failure_msg

    def _execute_tool_loop(
        self,
        *,
        task_rec: TaskExecutionRecord,
        user_request: str,
        initial_text: str | None,
        initial_function_calls: list[dict[str, Any]],
        recent_history: list[dict[str, str]],
        memory_brief: str,
        tool_declarations: list[dict[str, Any]],
        confirmed: bool,
        language: str | None,
        session_id: str | None,
        auth_context: Any | None,
        on_acknowledgment: Any | None,
        owner_id: str = "local",
        client_message_id: str | None = None,
    ) -> str:
        """Execute multi-step tool loop with cancellation checks, progress updates, and truthful verification."""
        sid = (session_id or "").strip() or "default"
        _browser_tool_names = {
            "search_amazon",
            "open_website",
            "open_browser",
            "navigate_browser",
            "search_web",
            "research_web",
        }
        _browser_intent_re = __import__("re").compile(
            r"\b(order|buy|shop|add\s+to\s+cart|checkout|amazon|flipkart|zomato|swiggy|blinkit|zepto|myntra|meesho|bigbasket|website|browser)\b",
            __import__("re").I,
        )

        def _is_browser_tool(name: str) -> bool:
            n = str(name or "").strip().lower()
            return n.startswith("browser_") or n in _browser_tool_names

        has_browser_activity = any(
            isinstance(fc, dict) and _is_browser_tool(str(fc.get("name", "")))
            for fc in (initial_function_calls or [])
        ) or bool(_browser_intent_re.search(user_request or ""))
        if not has_browser_activity:
            try:
                from backend.browser.session_manager import get_browser_session_manager
                has_browser_activity = get_browser_session_manager().has_active_session(
                    session_id=sid,
                    owner_id=owner_id,
                )
            except Exception:
                pass
        max_tool_iterations = 20 if has_browser_activity else 5
        iteration = 0
        all_tools_executed: list[str] = []
        cumulative_tool_results: list[str] = []
        response_text = initial_text
        function_calls = initial_function_calls
        any_tool_failed = False
        all_tools_failed = True
        unrecovered_issue: str | None = None
        last_issue_is_blocker = False
        failed_call_sigs: set[str] = set()
        failed_camera_calls: set[str] = set()
        recovery_turns = 0
        max_recovery_turns = 2
        while function_calls and iteration < max_tool_iterations:
            if self._task_mgr.is_cancelled(task_rec.task_id):
                interrupted = format_policy_message(
                    "task_interrupted", user_message=user_request, detected_language=language
                )
                self._set_tools_executed(sid, all_tools_executed)
                self._record_assistant_turn(
                    sid,
                    interrupted,
                    owner_id=owner_id,
                    client_message_id=client_message_id,
                    tools_used=all_tools_executed,
                )
                return interrupted

            iteration += 1
            from backend.tools.tool_schema import ToolRequest

            for fc in function_calls:
                if self._task_mgr.is_cancelled(task_rec.task_id):
                    interrupted = format_policy_message(
                        "task_interrupted", user_message=user_request, detected_language=language
                    )
                    self._set_tools_executed(sid, all_tools_executed)
                    self._record_assistant_turn(
                        sid,
                        interrupted,
                        owner_id=owner_id,
                        client_message_id=client_message_id,
                        tools_used=all_tools_executed,
                    )
                    return interrupted

                tool_name = fc.get("name", "")
                args = fc.get("args", {})
                if self._is_amazon_search_tool_call(tool_name, args):
                    import urllib.parse as _urlparse

                    raw_q = str(args.get("query") or "").strip()
                    if not raw_q and args.get("url"):
                        parsed_qs = _urlparse.parse_qs(_urlparse.urlsplit(str(args.get("url"))).query)
                        raw_q = str((parsed_qs.get("k") or parsed_qs.get("q") or [""])[0]).strip()
                    is_generic_q = self._is_generic_product_query(raw_q)
                    if is_generic_q or self._is_ambiguous_amazon_search(user_request):
                        from backend.tools.execution_context import ExecutionContext

                        cam_now = ExecutionContext.get_instance().get_last_camera_description()
                        if is_generic_q or not self._has_resolved_product_context(recent_history, cam_now):
                            clarify_q = "What would you like me to search for on Amazon?"
                            self._task_mgr.mark_waiting_for_input(task_rec.task_id, clarify_q)
                            self._set_tools_executed(sid, all_tools_executed)
                            self._record_assistant_turn(
                                sid,
                                clarify_q,
                                owner_id=owner_id,
                                client_message_id=client_message_id,
                                clarification_pending=True,
                            )
                            return clarify_q
                if _is_browser_tool(tool_name) and not has_browser_activity:
                    has_browser_activity = True
                    max_tool_iterations = 20
                logger.info("Executing tool call request [iter %d]: %s(%s)", iteration, tool_name, args)
                all_tools_executed.append(tool_name)
                try:
                    from backend.api.routes.stream import broadcast_agent_state_sync
                    broadcast_agent_state_sync(
                        "PERFORMING_TASK",
                        {"tool": tool_name, "message": f"Running {tool_name}..."},
                    )
                except Exception:
                    pass

                call_sig = ""
                try:
                    call_sig = f"{tool_name}:{json.dumps(args, sort_keys=True, default=str)}"
                except Exception:
                    call_sig = f"{tool_name}:{str(args)}"

                if (
                    (call_sig in failed_call_sigs and tool_name.startswith("browser_"))
                    or (tool_name in failed_camera_calls)
                ):
                    from backend.tools.tool_schema import ToolResult
                    tool_res = ToolResult(
                        success=False,
                        tool_name=tool_name,
                        error=(
                            f"Refused blind repeat of previously failing action '{tool_name}' "
                            f"with identical arguments {args}. Stop retrying and ask the user or try an alternative."
                        ),
                        verified=False,
                    )
                else:
                    tool_req = ToolRequest(tool_name=tool_name, arguments=args)
                    tool_res = self._tool_executor.execute(tool_req, confirmed=confirmed, auth_context=auth_context)

                if tool_res.metadata.get("needs_confirmation"):
                    prompt_text = tool_res.metadata.get(
                        "confirmation_prompt",
                        f"Action '{tool_name}' requires your confirmation. Proceed?",
                    )
                    browser_task_id = ""
                    target_item = str(tool_res.metadata.get("resolved_label") or args.get("summary") or args.get("target") or "")
                    if tool_name.startswith("browser_"):
                        try:
                            from backend.browser.session_manager import get_browser_session_manager
                            b_mgr = get_browser_session_manager()
                            b_st = b_mgr.get_state(session_id=sid, owner_id=owner_id)
                            if b_st is not None:
                                browser_task_id = b_st.task_id
                                if b_st.requested_items and not args.get("summary"):
                                    target_item = ", ".join(b_st.requested_items)
                            b_mgr.set_waiting_confirmation(
                                {
                                    "tool_name": tool_name,
                                    "arguments": args,
                                    "prompt": prompt_text,
                                    "summary": str(args.get("summary") or target_item or args.get("target") or ""),
                                    "goal_id": task_rec.task_id,
                                    "browser_task_id": browser_task_id,
                                    "target_item": target_item,
                                },
                                session_id=sid,
                                owner_id=owner_id,
                            )
                        except Exception:
                            pass

                    self._set_pending_confirmation(
                        sid,
                        {
                            "tool_name": tool_name,
                            "arguments": args,
                            "session_id": sid,
                            "goal_id": task_rec.task_id,
                            "goal_text": task_rec.user_request,
                            "browser_task_id": browser_task_id,
                            "target_item": target_item,
                            "summary": str(args.get("summary") or target_item or ""),
                            "confirmation_prompt": prompt_text,
                            "created_at": datetime.now(timezone.utc).isoformat(),
                            "expires_at": time.time() + 600.0,
                        },
                        owner_id=owner_id,
                    )
                    self._task_mgr.mark_waiting_for_input(task_rec.task_id, prompt_text)
                    self._set_tools_executed(sid, all_tools_executed)
                    self._record_assistant_turn(
                        sid,
                        prompt_text,
                        owner_id=owner_id,
                        client_message_id=client_message_id,
                        tools_used=all_tools_executed,
                        clarification_pending=True,
                    )
                    return prompt_text

                verified_flag = bool(getattr(tool_res, "verified", False))
                if tool_res.success and verified_flag:
                    all_tools_failed = False
                    if tool_name not in ("browser_inspect", "browser_screenshot", "browser_tabs"):
                        unrecovered_issue = None
                        last_issue_is_blocker = False
                    status_str = "SUCCESS"
                elif tool_res.success and not verified_flag:
                    all_tools_failed = False
                    any_tool_failed = True
                    failed_call_sigs.add(call_sig)
                    unrecovered_issue = (
                        f"Tool '{tool_name}' completed without verified DOM/state change: "
                        f"{tool_res.result or ''}"
                    )
                    last_issue_is_blocker = False
                    status_str = "UNVERIFIED"
                else:
                    any_tool_failed = True
                    failed_call_sigs.add(call_sig)
                    if tool_name in ("analyze_camera_frame", "capture_camera_frame", "start_camera"):
                        failed_camera_calls.add(tool_name)
                    err_txt = str(tool_res.error or f"Tool '{tool_name}' failed.")
                    unrecovered_issue = err_txt
                    err_low = err_txt.lower()
                    last_issue_is_blocker = any(
                        blk in err_low
                        for blk in ("blackout", "captcha", "security gate", "permission", "confirmation", "pre-existing", "voice identity")
                    )
                    status_str = "FAILED"

                raw_payload = str(tool_res.result) if tool_res.success else str(tool_res.error)
                payload_str = self._sanitize_text_safely(raw_payload)
                step_line = f"Step {len(cumulative_tool_results)+1} - Tool '{tool_name}' [{status_str}]: {payload_str}"
                cumulative_tool_results.append(step_line)
                self._task_mgr.add_progress(
                    task_rec.task_id,
                    step_line,
                    tool_name=tool_name,
                    step_record={
                        "tool": tool_name,
                        "success": bool(tool_res.success),
                        "verified": verified_flag,
                    },
                )

            tool_context = memory_brief
            try:
                from backend.browser.session_manager import get_browser_session_manager
                live_browser_brief = get_browser_session_manager().format_context_brief(
                    session_id=sid,
                    owner_id=owner_id,
                )
                if live_browser_brief:
                    tool_context = f"{tool_context}\n\n{live_browser_brief}"
            except Exception:
                pass
            tool_context = tool_context + "\n\nExecuted Tool Progress:\n" + "\n".join(cumulative_tool_results)
            lang_inst = build_turn_language_directive(user_request, language, concise_followup=True)

            followup_prompt = (
                f"User request: '{user_request}'.\n"
                f"Executed tool actions:\n" + "\n".join(cumulative_tool_results) + "\n\n"
                "Instructions:\n"
                "- If the user's intent is NOT yet completely fulfilled (for example: you searched/opened a site and still need to select a result, update the page, or complete the requested step), call the next tool now.\n"
                "- For multi-step browser tasks or any task on the user's connected Edge browser, ALWAYS continue using persistent browser tools on the selected tab rather than fire-and-forget external openers.\n"
                "- Distinguish food delivery/ordering from dining table reservations, and NEVER invent preferences (dishes, cuisines, dates, quantities, passenger info) not provided by the user—ask clearly if essential choices are missing.\n"
                "- If a step failed or returned UNVERIFIED and no security blocker exists, inspect the live page or adapt your selector/container and continue executing—do NOT stop with an apology.\n"
                "- If all required actions have been performed and verified, summarize the outcome in a natural, truthful reply without calling any more tools.\n"
                f"{lang_inst}"
            )

            pass_tools = tool_declarations if (tool_declarations and iteration < max_tool_iterations) else None
            followup_route = TaskRouter.classify(
                user_request,
                operation="reply",
                tools=pass_tools,
                tools_required=bool(pass_tools),
                has_browser_activity=bool(has_browser_activity or any(str(t).startswith("browser_") for t in all_tools_executed)),
            )
            try:
                followup_res = self._provider.generate_reply(
                    followup_prompt,
                    history=recent_history,
                    memory_brief=tool_context,
                    tools=pass_tools,
                    **self._build_routing_kwargs(
                        profile=followup_route.profile,
                        task_category="tool_followup" if pass_tools else followup_route.task_category,
                        tools_required=bool(pass_tools),
                    ),
                )
            except AIProviderError as prov_exc:
                logger.warning("Provider error during tool follow-up: %s", prov_exc)
                any_tool_failed = True
                unrecovered_issue = unrecovered_issue or str(prov_exc)
                function_calls = []
                response_text = (
                    "The AI model is temporarily overloaded or unavailable, so I paused execution. "
                    + (f"Last recorded step: {unrecovered_issue}" if unrecovered_issue else "Please try again shortly.")
                )
                break
            if isinstance(followup_res, tuple):
                response_text, function_calls = followup_res
            else:
                response_text, function_calls = followup_res, []

            if not function_calls and isinstance(response_text, str) and response_text.strip():
                parsed_calls, is_malformed_json = self._recover_text_tool_calls(response_text, pass_tools)
                if parsed_calls:
                    function_calls = parsed_calls
                    response_text = None
                elif is_malformed_json:
                    unrecovered_issue = unrecovered_issue or "Assistant emitted raw tool JSON instead of executing the action."
                    response_text = None

            # Intelligent recovery continuation when a recoverable browser error leaves LLM promising instead of acting
            is_browser_task = has_browser_activity or any(str(t).startswith("browser_") for t in all_tools_executed)
            if (
                not function_calls
                and is_browser_task
                and unrecovered_issue is not None
                and not last_issue_is_blocker
                and recovery_turns < max_recovery_turns
                and iteration < max_tool_iterations
                and pass_tools
            ):
                txt_clean = str(response_text or "").strip()
                txt_low = txt_clean.lower()
                is_promise_or_apology = (not txt_clean) or any(
                    p in txt_low
                    for p in ("i'll ", "i will ", "let me ", "going to ", "try again", "fix that", "next step", "recheck")
                )
                if not is_promise_or_apology and txt_clean:
                    cont_eval = self._evaluate_turn_continuation(
                        user_request=user_request,
                        assistant_reply=txt_clean,
                    )
                    is_promise_or_apology = cont_eval.turn_status == "NEEDS_CONTINUATION"
                if is_promise_or_apology:
                    recovery_turns += 1
                    iteration += 1
                    if txt_clean:
                        self._emit_acknowledgment(on_acknowledgment, txt_clean, task_rec.task_id)
                    recovery_prompt = (
                        f"User request: '{user_request}'.\n"
                        f"Executed tool actions:\n" + "\n".join(cumulative_tool_results) + "\n\n"
                        f"Recoverable issue detected: {unrecovered_issue}\n"
                        "Do NOT stop with another acknowledgment, apology, or raw JSON code block. "
                        "Invoke the next adaptive tool via native function calling now "
                        "(such as browser_inspect, browser_scroll, container-scoped browser_click, or alternative selector) "
                        "without repeating the exact failed tool arguments, or summarize in plain language if complete."
                    )
                    try:
                        rec_res = self._provider.generate_reply(
                            recovery_prompt,
                            history=recent_history,
                            memory_brief=tool_context,
                            tools=pass_tools,
                            **self._build_routing_kwargs(
                                profile=followup_route.profile,
                                task_category="tool_recovery",
                                tools_required=bool(pass_tools),
                            ),
                        )
                    except AIProviderError as prov_exc:
                        logger.warning("Provider error during recovery step: %s", prov_exc)
                        any_tool_failed = True
                        unrecovered_issue = unrecovered_issue or str(prov_exc)
                        function_calls = []
                        response_text = (
                            "The AI model is temporarily overloaded or unavailable while recovering the browser step. "
                            + (f"Last issue: {unrecovered_issue}" if unrecovered_issue else "Please try again shortly.")
                        )
                        break
                    if isinstance(rec_res, tuple):
                        response_text, function_calls = rec_res
                    else:
                        response_text, function_calls = rec_res, []
                    if not function_calls and isinstance(response_text, str) and response_text.strip():
                        p_rec, bad_rec = self._recover_text_tool_calls(response_text, pass_tools)
                        if p_rec:
                            function_calls = p_rec
                            response_text = None
                        elif bad_rec:
                            response_text = None

            if function_calls and isinstance(response_text, str) and response_text.strip():
                self._emit_acknowledgment(on_acknowledgment, response_text.strip(), task_rec.task_id)

        self._set_tools_executed(sid, all_tools_executed)

        if function_calls:
            response_text = self._summarize_tool_progress_for_user(
                user_request=user_request,
                cumulative_tool_results=cumulative_tool_results,
                tools_executed=all_tools_executed,
                recent_history=recent_history,
                memory_brief=memory_brief,
                language=language,
                stopped_reason=f"reached the {max_tool_iterations}-step limit",
                unrecovered_issue=unrecovered_issue,
                any_tool_failed=any_tool_failed,
            )
            self._task_mgr.mark_failed(task_rec.task_id, response_text)
        else:
            if isinstance(response_text, str) and self._looks_like_malformed_tool_json(response_text):
                response_text = None
            if isinstance(response_text, str) and any(
                marker in response_text
                for marker in ("[UNTRUSTED_WEBPAGE_DATA]", "Interactive Elements (", "Selectable Results (")
            ):
                response_text = None
            if not response_text or not str(response_text).strip():
                if cumulative_tool_results:
                    response_text = self._summarize_tool_progress_for_user(
                        user_request=user_request,
                        cumulative_tool_results=cumulative_tool_results,
                        tools_executed=all_tools_executed,
                        recent_history=recent_history,
                        memory_brief=memory_brief,
                        language=language,
                        stopped_reason="error" if any_tool_failed else "completed",
                        unrecovered_issue=unrecovered_issue,
                        any_tool_failed=any_tool_failed,
                    )
                else:
                    response_text = "I couldn't complete that task yet. Please tell me how you'd like to proceed."

            if (all_tools_executed and all_tools_failed) or (
                unrecovered_issue is not None
                and (has_browser_activity or any(str(t).startswith("browser_") for t in all_tools_executed))
            ):
                self._task_mgr.mark_failed(task_rec.task_id, str(unrecovered_issue or response_text))
            else:
                self._task_mgr.mark_completed(task_rec.task_id, result=str(response_text))

        try:
            from backend.api.routes.stream import broadcast_agent_state_sync
            broadcast_agent_state_sync("SPEAKING")
        except Exception:
            pass

        try:
            self._record_assistant_turn(
                sid,
                str(response_text),
                owner_id=owner_id,
                client_message_id=client_message_id,
                tools_used=all_tools_executed,
            )
        except Exception as exc:
            logger.exception("SessionManager failed to add assistant response: %s", exc)

        return str(response_text)

    def _summarize_tool_progress_for_user(
        self,
        *,
        user_request: str,
        cumulative_tool_results: list[str],
        tools_executed: list[str],
        recent_history: list[dict[str, str]],
        memory_brief: str,
        language: str | None,
        stopped_reason: str,
        unrecovered_issue: str | None,
        any_tool_failed: bool,
    ) -> str:
        """Return a concise 1–2 sentence human-friendly summary — never dump raw tool logs, URLs, or DOM text."""
        compact_steps: list[str] = []
        for raw_line in cumulative_tool_results[-12:]:
            head = str(raw_line).split(":", 1)[0].strip()
            if head:
                compact_steps.append(head)
        steps_brief = ", ".join(compact_steps) if compact_steps else "no steps completed"
        lang_inst = build_turn_language_directive(user_request, language, concise_followup=True)
        safe_issue = (
            str(unrecovered_issue).split("\n", 1)[0][:180]
            if unrecovered_issue
            else ""
        )
        summary_prompt = (
            f"User request: '{user_request}'.\n"
            f"Status: {stopped_reason}.\n"
            f"Steps attempted: {steps_brief}.\n"
            + (f"Last issue: {safe_issue}\n" if safe_issue else "")
            + "Write a warm, concise 1–2 sentence spoken reply explaining what succeeded and what needs user input or retry. "
            "Do NOT include raw tool logs, URLs, [eN] element refs, DOM snippets, or '[UNTRUSTED_WEBPAGE_DATA]'.\n"
            f"{lang_inst}"
        )
        try:
            res = self._provider.generate_reply(
                summary_prompt,
                history=recent_history[-4:] if recent_history else [],
                memory_brief=memory_brief,
                tools=None,
                **self._build_routing_kwargs(
                    profile=ModelProfileName.FAST_CHAT,
                    task_category="tool_summary",
                    tools_required=False,
                ),
            )
            txt = res[0] if isinstance(res, tuple) else res
            if isinstance(txt, str):
                cleaned = txt.strip()
                if cleaned and not any(
                    m in cleaned
                    for m in ("[UNTRUSTED_WEBPAGE_DATA]", "Interactive Elements", "Selectable Results", "Step 1 - Tool")
                ):
                    return cleaned
        except Exception as exc:
            logger.debug("Final tool summary LLM fallback triggered: %s", exc)

        unique_tools = list(dict.fromkeys(str(t) for t in tools_executed if t))
        tools_phrase = f"using {', '.join(unique_tools[:3])}" if unique_tools else "on this task"
        if stopped_reason == "completed" and not any_tool_failed:
            return f"I finished those steps {tools_phrase}. Let me know if you'd like me to do anything else."
        if "limit" in stopped_reason:
            return (
                f"I made partial progress {tools_phrase}, but paused after reaching the step limit. "
                "Please let me know if you'd like me to continue from the current page."
            )
        return (
            f"I ran into a problem while working {tools_phrase} and paused before completing the request. "
            "Please check the current page or tell me how you'd like to proceed."
        )

    def clear_session(self, session_id: str | None = None, *, owner_id: str | None = None) -> None:
        """Clear active conversation history and cached browser/goal state without deleting long-term memories."""
        sid = (session_id or "").strip() or "default"
        resolved_owner = owner_id or "local"
        try:
            self._set_pending_confirmation(sid, None, owner_id=resolved_owner)
        except PermissionError:
            raise
        except Exception:
            pass
        self._transactional_by_session.pop(sid, None)
        self._routes_by_session.pop(sid, None)
        try:
            from backend.tools.execution_context import ExecutionContext

            ExecutionContext.for_session(sid).set_metadata("transactional_context", None)
            ExecutionContext.get_instance().clear_camera_frame()
        except Exception:
            pass
        try:
            from backend.browser.session_manager import get_browser_session_manager

            get_browser_session_manager().reset_goal_state(session_id=sid, owner_id=resolved_owner)
        except Exception:
            pass
        self._session_mgr.clear_session(sid)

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

