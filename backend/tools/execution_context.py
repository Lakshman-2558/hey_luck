"""Shared ExecutionContext for maintaining state between plan steps and preserving completed work."""

from __future__ import annotations

import contextvars
import threading
import time
from contextlib import contextmanager
from typing import Any, Iterator
from pydantic import BaseModel, Field

from backend.core.logging import get_logger

logger = get_logger(__name__)


class ExecutionState(BaseModel):
    """Container for shared execution variables across steps."""

    active_word_doc_name: str | None = None
    active_ppt_presentation_name: str | None = None
    active_slide_index: int = 1
    active_browser_window: str | None = None
    current_youtube_video_id: str | None = None
    current_url: str | None = None
    last_saved_file_path: str | None = None
    last_verified_action: str | None = None
    last_screen_observation: dict[str, Any] | None = None
    last_camera_observation: dict[str, Any] | None = None
    last_camera_image_bytes: bytes | None = None
    last_camera_description: str | None = None
    last_camera_extracted_text: str | None = None
    last_camera_ocr_success: bool = False
    last_camera_timestamp: float = 0.0
    active_camera_state: str = "OFF"
    latest_observations: dict[str, Any] = Field(default_factory=dict)
    completed_steps: list[dict[str, Any]] = Field(default_factory=list)
    verification_history: list[dict[str, Any]] = Field(default_factory=list)
    failed_actions: list[dict[str, Any]] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ExecutionContext:
    """Thread-safe singleton/session execution context shared across tool invocations."""

    _instance: ExecutionContext | None = None
    _session_contexts: dict[str, ExecutionContext] = {}
    _registry_lock = threading.RLock()
    _current_session_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
        "hey_luck_exec_session_id",
        default=None,
    )

    def __init__(self, session_id: str | None = None) -> None:
        self._session_id = session_id or "default"
        self._lock = threading.RLock()
        self._hydrated_from_db: bool = False
        self._state = ExecutionState()
        self._active_word_doc_obj: Any = None
        self._active_ppt_pres_obj: Any = None
        self._mock_playback_signal: bool = False

    @classmethod
    def get_current_session_id(cls) -> str | None:
        """Return the session ID currently bound to this thread/coroutine context."""
        return cls._current_session_var.get()

    @classmethod
    def for_session(cls, session_id: str | None = None) -> ExecutionContext:
        """Return the isolated ExecutionContext bound to ``session_id`` (or active contextvar)."""
        sid = (session_id or "").strip() or cls._current_session_var.get()
        if not sid or sid == "default":
            with cls._registry_lock:
                if cls._instance is None:
                    cls._instance = cls(session_id="default")
                return cls._instance
        with cls._registry_lock:
            ctx = cls._session_contexts.get(sid)
            if ctx is None:
                ctx = cls(session_id=sid)
                cls._session_contexts[sid] = ctx
            return ctx

    @classmethod
    @contextmanager
    def bind_session(cls, session_id: str | None) -> Iterator[ExecutionContext]:
        """Context manager binding all ``ExecutionContext.get_instance()`` lookups to ``session_id``."""
        clean_sid = (session_id or "").strip() or "default"
        token = cls._current_session_var.set(clean_sid)
        try:
            yield cls.for_session(clean_sid)
        finally:
            try:
                cls._current_session_var.reset(token)
            except ValueError:
                # Streaming generators iterated across worker threads may finalize in another Context
                cls._current_session_var.set(None)

    @classmethod
    def get_instance(cls, session_id: str | None = None) -> ExecutionContext:
        return cls.for_session(session_id)

    @classmethod
    def reset_instance(cls, session_id: str | None = None) -> None:
        with cls._registry_lock:
            clean_sid = (session_id or "").strip()
            if clean_sid and clean_sid != "default":
                cls._session_contexts[clean_sid] = cls(session_id=clean_sid)
            elif clean_sid == "default":
                cls._instance = cls(session_id="default")
            else:
                cls._instance = cls(session_id="default")
                cls._session_contexts.clear()

    def reset_session(self) -> None:
        """Resets per-goal execution state while keeping singleton instance intact."""
        with self._lock:
            self._state.completed_steps.clear()
            self._state.verification_history.clear()
            self._state.failed_actions.clear()
            self._state.last_verified_action = None
            self._mock_playback_signal = False
            self._clear_camera_frame_locked()
            logger.debug("[EXEC_CONTEXT] session reset")

    # Completed steps and history tracking
    def record_completed_step(
        self,
        step_id: str,
        tool_name: str,
        description: str,
        tool_result: Any,
        verification: Any = None,
    ) -> None:
        """Records a successfully verified step. Completed steps survive replanning."""
        with self._lock:
            v_dict: dict[str, Any] = {}
            if verification is not None:
                if hasattr(verification, "to_dict"):
                    v_dict = verification.to_dict()
                elif hasattr(verification, "model_dump"):
                    v_dict = verification.model_dump()
                elif isinstance(verification, dict):
                    v_dict = verification

            entry = {
                "step_id": step_id,
                "tool_name": tool_name,
                "action": tool_name,
                "description": description,
                "result": getattr(tool_result, "result", str(tool_result)),
                "verified": getattr(tool_result, "verified", True),
                "verification": v_dict,
                "timestamp": time.time(),
            }
            self._state.completed_steps.append(entry)

            if v_dict:
                self._state.verification_history.append(v_dict)
            self._state.last_verified_action = tool_name
            logger.debug("[EXEC_CONTEXT] recorded completed step '%s' (%s)", step_id, tool_name)

    def record_failed_action(
        self,
        step_id: str,
        tool_name: str,
        description: str,
        error: str,
        verification: Any = None,
    ) -> None:
        """Records an unverified or failed action to prevent blind retries."""
        with self._lock:
            v_dict: dict[str, Any] = {}
            if verification is not None:
                if hasattr(verification, "to_dict"):
                    v_dict = verification.to_dict()
                elif hasattr(verification, "model_dump"):
                    v_dict = verification.model_dump()
                elif isinstance(verification, dict):
                    v_dict = verification

            entry = {
                "step_id": step_id,
                "tool_name": tool_name,
                "description": description,
                "error": error,
                "verification": v_dict,
                "timestamp": time.time(),
            }
            self._state.failed_actions.append(entry)
            if v_dict:
                self._state.verification_history.append(v_dict)
            logger.debug("[EXEC_CONTEXT] recorded failed action '%s' (%s)", step_id, tool_name)

    def get_completed_steps(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._state.completed_steps)

    def get_verification_history(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._state.verification_history)

    def get_failed_actions(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._state.failed_actions)

    # Destructive Action Classification
    @staticmethod
    def is_destructive_action(tool_name: str, arguments: dict[str, Any] | None = None) -> bool:
        """Classifies whether an action is destructive or non-idempotent.

        Destructive actions must NEVER be retried blindly.
        """
        clean_name = (tool_name or "").strip().lower()
        args = arguments or {}

        # 1. Known destructive tool names
        DESTRUCTIVE_TOOLS = {
            "close_application",
            "delete_file",
            "remove_file",
            "kill_process",
            "terminate_task",
            "poweroff",
            "reboot",
            "empty_trash",
        }
        if clean_name in DESTRUCTIVE_TOOLS:
            return True

        # 2. Tools with destructive keyword parameters
        for k, v in args.items():
            k_low = str(k).lower()
            v_low = str(v).lower()
            if any(term in k_low for term in ("overwrite", "delete", "remove", "truncate")) and v is True:
                return True
            if "mode" in k_low and any(term in v_low for term in ("overwrite", "truncate", "w+")):
                return True

        # 3. Non-idempotent mutations like sending emails or irreversible submissions
        IRREVERSIBLE_MUTATIONS = {
            "send_email",
            "delete_email",
            "delete_event",
            "submit_order",
            "execute_payment",
            "browser_confirm_submit",
        }
        if clean_name in IRREVERSIBLE_MUTATIONS:
            return True

        return False

    # Word COM state
    def set_word_document(self, doc_obj: Any, name: str | None = None) -> None:
        with self._lock:
            self._active_word_doc_obj = doc_obj
            self._state.active_word_doc_name = name or (getattr(doc_obj, "Name", "Document1") if doc_obj else None)
            logger.debug("[EXEC_CONTEXT] active Word document set to '%s'", self._state.active_word_doc_name)

    def get_word_document(self) -> Any:
        with self._lock:
            return self._active_word_doc_obj

    # PowerPoint COM state
    def set_ppt_presentation(self, pres_obj: Any, name: str | None = None) -> None:
        with self._lock:
            self._active_ppt_pres_obj = pres_obj
            self._state.active_ppt_presentation_name = name or (getattr(pres_obj, "Name", "Presentation1") if pres_obj else None)
            logger.debug("[EXEC_CONTEXT] active PPT presentation set to '%s'", self._state.active_ppt_presentation_name)

    def get_ppt_presentation(self) -> Any:
        with self._lock:
            return self._active_ppt_pres_obj

    def set_active_slide_index(self, index: int) -> None:
        with self._lock:
            self._state.active_slide_index = max(1, index)
            logger.debug("[EXEC_CONTEXT] active slide index set to %d", self._state.active_slide_index)

    def get_active_slide_index(self) -> int:
        with self._lock:
            return self._state.active_slide_index

    # Browser & YouTube state
    def set_browser_window(self, title: str) -> None:
        with self._lock:
            self._state.active_browser_window = title

    def set_current_url(self, url: str) -> None:
        with self._lock:
            self._state.current_url = url

    def set_youtube_video_id(self, video_id: str) -> None:
        with self._lock:
            self._state.current_youtube_video_id = video_id

    # File saving state
    def set_saved_file_path(self, path: str) -> None:
        with self._lock:
            self._state.last_saved_file_path = path

    def get_saved_file_path(self) -> str | None:
        with self._lock:
            return self._state.last_saved_file_path

    # Verification snapshot
    def record_verification(
        self,
        action: str,
        details: dict[str, Any],
        verified: bool = True,
        method: str = "unspecified",
    ) -> None:
        with self._lock:
            self._state.last_verified_action = action
            self._state.metadata[f"{action}_details"] = details
            rec = {
                "action_attempted": action,
                "observation_attempted": True,
                "verification_method": method,
                "verified": verified,
                "evidence": details,
                "timestamp": time.time(),
            }
            self._state.verification_history.append(rec)

    # Screen Observation state
    def set_screen_observation(self, obs: Any) -> None:
        with self._lock:
            if hasattr(obs, "model_dump"):
                d = obs.model_dump()
            elif isinstance(obs, dict):
                d = obs
            else:
                d = {"raw": str(obs)}
            self._state.last_screen_observation = d
            self._state.latest_observations = d
            logger.debug("[EXEC_CONTEXT] screen observation updated")

    def get_screen_observation(self) -> dict[str, Any] | None:
        with self._lock:
            return self._state.last_screen_observation

    def set_camera_observation(self, obs: Any) -> None:
        with self._lock:
            if hasattr(obs, "model_dump"):
                d = obs.model_dump()
            elif isinstance(obs, dict):
                d = obs
            else:
                d = {"raw": str(obs)}
            self._state.last_camera_observation = d
            self._state.latest_observations["camera"] = d
            logger.debug("[EXEC_CONTEXT] camera observation updated")

    def get_camera_observation(self) -> dict[str, Any] | None:
        with self._lock:
            return self._state.last_camera_observation

    def set_camera_frame(
        self,
        image_bytes: bytes | None,
        description: str = "",
        extracted_text: str = "",
        ocr_success: bool = False,
    ) -> None:
        """Stores in-memory camera observation strictly in volatile RAM (Rule 11, 12, 13).
        
        Never persisted to disk, never logged as raw bytes.
        """
        with self._lock:
            self._state.last_camera_image_bytes = image_bytes
            self._state.last_camera_description = description
            self._state.last_camera_extracted_text = extracted_text
            self._state.last_camera_ocr_success = bool(ocr_success and extracted_text and extracted_text.strip())
            self._state.last_camera_timestamp = time.time()
            self._state.last_camera_observation = {
                "description": description,
                "extracted_text": extracted_text,
                "ocr_success": self._state.last_camera_ocr_success,
                "timestamp": self._state.last_camera_timestamp,
            }
            self._state.latest_observations["camera"] = self._state.last_camera_observation
            logger.debug("[EXEC_CONTEXT] in-memory camera frame updated (ocr_success=%s)", self._state.last_camera_ocr_success)

    def get_last_camera_frame(self) -> bytes | None:
        """Returns the in-memory camera frame bytes if available."""
        with self._lock:
            return self._state.last_camera_image_bytes

    def get_last_camera_description(self) -> str | None:
        """Returns visual description of the last captured frame."""
        with self._lock:
            return self._state.last_camera_description

    def get_last_camera_extracted_text(self) -> str | None:
        """Returns verified OCR extracted text from the last camera frame."""
        with self._lock:
            return self._state.last_camera_extracted_text

    def is_last_camera_ocr_success(self) -> bool:
        """Returns True only if OCR was successfully performed and returned non-empty text."""
        with self._lock:
            return bool(
                self._state.last_camera_ocr_success
                and self._state.last_camera_extracted_text
                and self._state.last_camera_extracted_text.strip()
            )

    def _clear_camera_frame_locked(self) -> None:
        self._state.last_camera_image_bytes = None
        self._state.last_camera_description = None
        self._state.last_camera_extracted_text = None
        self._state.last_camera_ocr_success = False
        self._state.last_camera_timestamp = 0.0
        if "camera" in self._state.latest_observations:
            self._state.latest_observations.pop("camera", None)

    def clear_camera_frame(self) -> None:
        """Discards in-memory camera frame to prevent leaks into future unrelated tasks."""
        with self._lock:
            self._clear_camera_frame_locked()
            logger.debug("[EXEC_CONTEXT] camera frame cleared from RAM")

    def set_camera_state(self, state: str) -> None:
        with self._lock:
            self._state.active_camera_state = state
            logger.debug("[EXEC_CONTEXT] camera state set to: %s", state)

    def get_camera_state(self) -> str:
        with self._lock:
            return self._state.active_camera_state

    def update_observation(self, key: str, data: Any) -> None:
        """Stores or updates an observation under a key."""
        with self._lock:
            self._state.latest_observations[key] = data

    def get_latest_observations(self) -> dict[str, Any]:
        """Returns snapshot of current latest observations."""
        with self._lock:
            return dict(self._state.latest_observations)

    def set_metadata(self, key: str, value: Any) -> None:
        """Store a metadata key-value entry on this execution context."""
        with self._lock:
            self._state.metadata[key] = value

    def get_metadata(self, key: str, default: Any = None) -> Any:
        """Retrieve a metadata value from this execution context."""
        with self._lock:
            return self._state.metadata.get(key, default)

    def record_step_completion(
        self, step_name: str, action: str, result: Any, verified: bool = True, verification: Any = None
    ) -> None:
        """Helper alias to record completed step and verification."""
        self.record_completed_step(
            step_id=step_name,
            tool_name=action,
            description=f"Executed {action}",
            tool_result=result,
            verification=verification,
        )

    def get_state(self) -> ExecutionState:
        """Returns the internal ExecutionState object."""
        with self._lock:
            return self._state

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self._state.model_dump()

    def to_persistent_dict(self) -> dict[str, Any]:
        """Serialize safe, JSON-compatible execution state (excluding raw camera/COM objects)."""
        with self._lock:
            return {
                "active_word_doc_name": self._state.active_word_doc_name,
                "active_ppt_presentation_name": self._state.active_ppt_presentation_name,
                "active_slide_index": self._state.active_slide_index,
                "active_browser_window": self._state.active_browser_window,
                "current_youtube_video_id": self._state.current_youtube_video_id,
                "current_url": self._state.current_url,
                "last_saved_file_path": self._state.last_saved_file_path,
                "last_verified_action": self._state.last_verified_action,
                "latest_observations": dict(self._state.latest_observations),
                "completed_steps": list(self._state.completed_steps[-25:]),
                "verification_history": list(self._state.verification_history[-25:]),
                "failed_actions": list(self._state.failed_actions[-25:]),
                "metadata": dict(self._state.metadata),
            }

    def load_persistent_dict(self, data: dict[str, Any] | None) -> None:
        """Restore safe persisted context fields into this session's ExecutionContext."""
        if not isinstance(data, dict) or not data:
            return
        with self._lock:
            self._state.active_word_doc_name = data.get("active_word_doc_name")
            self._state.active_ppt_presentation_name = data.get("active_ppt_presentation_name")
            slide_idx = data.get("active_slide_index")
            if isinstance(slide_idx, int):
                self._state.active_slide_index = slide_idx
            self._state.active_browser_window = data.get("active_browser_window")
            self._state.current_youtube_video_id = data.get("current_youtube_video_id")
            self._state.current_url = data.get("current_url")
            self._state.last_saved_file_path = data.get("last_saved_file_path")
            self._state.last_verified_action = data.get("last_verified_action")
            if isinstance(data.get("latest_observations"), dict):
                self._state.latest_observations = dict(data["latest_observations"])
            if isinstance(data.get("completed_steps"), list):
                self._state.completed_steps = list(data["completed_steps"])
            if isinstance(data.get("verification_history"), list):
                self._state.verification_history = list(data["verification_history"])
            if isinstance(data.get("failed_actions"), list):
                self._state.failed_actions = list(data["failed_actions"])
            if isinstance(data.get("metadata"), dict):
                self._state.metadata = dict(data["metadata"])
            self._hydrated_from_db = True

    @property
    def is_hydrated(self) -> bool:
        with self._lock:
            return self._hydrated_from_db

    def mark_hydrated(self) -> None:
        with self._lock:
            self._hydrated_from_db = True


