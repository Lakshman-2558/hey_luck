"""Shared ExecutionContext for maintaining state between plan steps."""

from __future__ import annotations

import threading
from typing import Any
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
    metadata: dict[str, Any] = Field(default_factory=dict)


class ExecutionContext:
    """Thread-safe singleton/session execution context shared across tool invocations."""

    _instance: ExecutionContext | None = None
    _lock = threading.Lock()

    def __init__(self) -> None:
        self._state = ExecutionState()
        self._active_word_doc_obj: Any = None
        self._active_ppt_pres_obj: Any = None

    @classmethod
    def get_instance(cls) -> ExecutionContext:
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance

    @classmethod
    def reset_instance(cls) -> None:
        with cls._lock:
            cls._instance = cls()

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
    def record_verification(self, action: str, details: dict[str, Any]) -> None:
        with self._lock:
            self._state.last_verified_action = action
            self._state.metadata[f"{action}_details"] = details

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self._state.model_dump()
